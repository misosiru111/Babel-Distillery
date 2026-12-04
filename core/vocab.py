"""新出単語の判定と、単語ノート（40_Words/{言語}/{辞書形}.md）の索引。

- 単語ノートが無い語 = 新出単語。ただし学習者プロフィールでその言語にレベルが設定されていれば、
  LLM が「このレベルでは未知」と判定した語だけを新出とする（読める言語で基本語を拾わないため）。
- 新出単語は status: learning、確認画面でチェックを外した語は status: known で登録する。
- 確認テストに使われていない learning の語が一定数たまるとテストを作る（core/quiz.py）。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from core.config_loader import LanguageConfig, Settings
from core.interlinear import _locate
from core.llm_analyzer import AnalysisResult
from core.obsidian_writer import (
    VaultError,
    _read,
    _section_text,
    _split,
    resolve_vault,
    sanitize_filename,
    words_subdir,
)

_HEAD_SPLIT = re.compile(r"[,，、;；/／（(]")


# ---------------------------------------------------------------------------
# 文字列の正規化
# ---------------------------------------------------------------------------
def fold(s: str, equivalents: list[list[str]] | tuple = ()) -> str:
    """比較用の形: ラテン・ギリシア・キリル文字の発音区別符号（長音記号など）を外して小文字化し、
    equivalents（例: [["j", "i"], ["v", "u"]]）の綴りをそろえる。かな・漢字はそのまま。"""
    out = []
    for ch in unicodedata.normalize("NFC", s or ""):
        if ord(ch) < 0x0590:
            out.append("".join(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c)))
        else:
            out.append(ch)
    t = "".join(out).casefold()
    for pair in equivalents:
        if len(pair) == 2:
            t = t.replace(str(pair[0]).casefold(), str(pair[1]).casefold())
    return re.sub(r"\s+", " ", t).strip()


def lemma_head(cell: str) -> str:
    """辞書形セルの見出し部分（「carpō, carpere」→「carpō」、「give up」はそのまま）。"""
    head = _HEAD_SPLIT.split(cell or "", maxsplit=1)[0]
    head = re.sub(r"\s+", " ", head).strip(" *·.")
    return unicodedata.normalize("NFC", head)


def word_key(lemma: str, lang: LanguageConfig) -> str:
    k = fold(lemma_head(lemma), lang.answer_equivalents)
    return k if any(ch.isalpha() for ch in k) else ""


def token_lemma(cells: dict[str, str], lang: LanguageConfig) -> str:
    return lemma_head(cells.get(lang.lemma_column) or cells.get(lang.surface_column, ""))


# ---------------------------------------------------------------------------
# 単語ノートの索引
# ---------------------------------------------------------------------------
@dataclass
class WordInfo:
    key: str
    lemma: str
    stem: str  # ファイル名（拡張子なし）
    status: str  # learning | known
    no: int = 0
    meaning: str = ""
    pos: str = ""
    added: str = ""
    occurrences: str = ""  # 「出現」セクションの本文（確認テストの文脈に使う）


def scan_words(vault_root: str, settings: Settings, lang: LanguageConfig) -> dict[str, WordInfo]:
    """その言語の単語ノートを読み、辞書形の正規化キー → WordInfo を返す。"""
    try:
        vault = resolve_vault(vault_root)
    except VaultError:
        return {}
    d = vault / words_subdir(settings, lang.language_name)
    if not d.is_dir():
        return {}
    out: dict[str, WordInfo] = {}
    for p in sorted(d.glob("*.md")):
        st = _read(p)
        if st.error:
            continue
        doc = _split(st.text)
        fm = doc.fm or {}
        lemma = str(fm.get("lemma") or p.stem)
        key = word_key(lemma, lang)
        if not key:
            continue
        try:
            no = int(fm.get("no") or 0)
        except (TypeError, ValueError):
            no = 0
        out[key] = WordInfo(
            key=key, lemma=lemma, stem=p.stem,
            status="known" if str(fm.get("status") or "").strip() == "known" else "learning",
            no=no, meaning=str(fm.get("meaning") or ""), pos=str(fm.get("pos") or ""),
            added=str(fm.get("added") or ""),
            occurrences=_section_text(doc.body, settings.headings.word_occurrences).strip(),
        )
    return out


def next_no(index: dict[str, WordInfo]) -> int:
    return max((w.no for w in index.values()), default=0) + 1


# ---------------------------------------------------------------------------
# 新出単語の判定
# ---------------------------------------------------------------------------
def initial_flags(result: AnalysisResult, lang: LanguageConfig, index: dict[str, WordInfo],
                  learner_level: str = "") -> list[bool]:
    """解析直後の新出フラグ（語ごと）。同じ語が複数回出たら、すべての出現に同じフラグを付ける。"""
    keys = [word_key(token_lemma(t.cells, lang), lang) for t in result.tokens]
    hit: dict[str, bool] = {}
    for k, t in zip(keys, result.tokens):
        if not k or k in index:
            continue
        hit[k] = hit.get(k, False) or (not learner_level or t.unfamiliar)
    return [bool(k) and hit.get(k, False) for k in keys]


@dataclass
class WordEntry:
    """今回の保存で単語ノートに反映する 1 語。"""

    key: str
    lemma: str
    stem: str
    action: str  # new（学習する語として登録）| known（既知として登録）| seen（既存ノートに出現を追記）| relearn（known → learning）
    token_ids: list[int] = field(default_factory=list)
    surfaces: list[str] = field(default_factory=list)
    meaning: str = ""
    pos: str = ""
    grammar: str = ""
    contexts: list[tuple[str, str]] = field(default_factory=list)  # (原文の文, その訳)
    no: int = 0


def sentence_texts(result: AnalysisResult, lang: LanguageConfig, source_text: str) -> list[tuple[str, str]]:
    """result.sentences ごとの (原文の文, 訳)。"""
    source = unicodedata.normalize("NFC", source_text or "")
    spans = _locate(source, [t.cells.get(lang.surface_column, "") for t in result.tokens])
    out = []
    for s in result.sentences:
        located = [spans[p] for p in range(s.first_token, s.last_token + 1) if p < len(spans) and spans[p]]
        if located:
            a, b = located[0][0], located[-1][1]
            # 文末の句読点まで含める
            m = re.match(r"[^\w\s]*", source[b:])
            src = source[a:b + (m.end() if m else 0)]
        else:
            src = " ".join(result.tokens[p].cells.get(lang.surface_column, "")
                           for p in range(s.first_token, min(s.last_token + 1, len(result.tokens))))
        tr = "".join(seg.text for seg in s.segments).strip()
        out.append((re.sub(r"\s+", " ", src).strip(), tr))
    return out


def collect_entries(
    edited: AnalysisResult,
    lang: LanguageConfig,
    flags: list[bool],
    defaults: list[bool],
    index: dict[str, WordInfo],
    *,
    original: AnalysisResult | None = None,
    source_text: str = "",
    start_no: int = 1,
) -> list[WordEntry]:
    """確認画面の内容から、単語ノートに反映する語を決める。

    flags    : 確認画面の「新出」チェック（edited.tokens と同じ長さ）
    defaults : 解析直後の新出フラグ。チェックを外された新出語は「既知」として登録する
    """
    n = len(edited.tokens)
    flags = list(flags) + [False] * (n - len(flags))
    if len(defaults) != n:  # 行の追加・削除があった場合は、既知としての登録は行わない
        defaults = [False] * n
    # 文の対応は行数が変わっていなければ使える
    sent_of: dict[int, tuple[str, str]] = {}
    if original is not None and len(original.tokens) == n and original.sentences:
        for s, txt in zip(original.sentences, sentence_texts(original, lang, source_text)):
            for p in range(s.first_token, s.last_token + 1):
                sent_of[p] = txt

    entries: dict[str, WordEntry] = {}
    for i, t in enumerate(edited.tokens):
        lemma = token_lemma(t.cells, lang)
        k = word_key(lemma, lang)
        if not k:
            continue
        e = entries.get(k)
        if e is None:
            e = entries[k] = WordEntry(
                key=k, lemma=index[k].lemma if k in index else lemma,
                stem=index[k].stem if k in index else sanitize_filename(lemma),
                action="",
                meaning=t.cells.get(lang.meaning_column or "", "") if lang.meaning_column else "",
                grammar=t.cells.get(lang.grammar_column or "", "") if lang.grammar_column else "",
            )
            e.pos = re.split(r"[・,、/（(]", e.grammar, maxsplit=1)[0].strip()
        e.token_ids.append(i)
        surf = t.cells.get(lang.surface_column, "").strip()
        if surf and surf not in e.surfaces:
            e.surfaces.append(surf)
        if i in sent_of and sent_of[i] not in e.contexts:
            e.contexts.append(sent_of[i])

    out: list[WordEntry] = []
    no = start_no
    for k, e in entries.items():
        checked = any(flags[i] for i in e.token_ids)
        was_new = any(defaults[i] for i in e.token_ids)
        if k in index:
            e.action = "relearn" if checked and index[k].status == "known" else "seen"
        elif checked:
            e.action = "new"
        elif was_new:
            e.action = "known"
        else:
            continue  # レベル上すでに知っている語（ノートは作らない）
        if e.action in ("new", "known"):
            e.no, no = no, no + 1
        out.append(e)
    return out


def word_links(entries: list[WordEntry], settings: Settings, lang_key: str) -> dict[int, str]:
    """語の通し番号 → 単語ノートのパス（拡張子なし）。テキストノートの辞書形をリンクにする。"""
    sub = words_subdir(settings, lang_key)
    return {i: f"{sub}/{e.stem}" for e in entries for i in e.token_ids}


def untested(index: dict[str, WordInfo], tested_keys: set[str]) -> list[WordInfo]:
    """確認テストにまだ使われていない学習中の語（登録順）。"""
    return sorted(
        (w for w in index.values() if w.status == "learning" and w.key not in tested_keys),
        key=lambda w: (w.no or 10**9, w.stem.lower()),
    )


def words_dir_path(vault_root: str, settings: Settings, lang_key: str) -> Path | None:
    try:
        return resolve_vault(vault_root) / words_subdir(settings, lang_key)
    except VaultError:
        return None

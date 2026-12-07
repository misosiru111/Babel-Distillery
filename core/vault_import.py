"""以前の版で書き出した Obsidian Vault を、学習データ（core/store.py）に取り込む。

何度実行しても重複しない（同じ単語・出会い・用例・テストは 1 回だけ）。Vault のファイルには触れない。

- 40_Words/{言語}/*.md  → 単語（状態・番号・意味・品詞）と出会い。決まった見出し以外に書いた内容はメモへ
- 50_Tests/{言語}/*.json → 確認テストと受験記録（ホームの到達度もそのまま引き継ぐ）
- 10_Texts/{言語}/*.md  → 文章（原文・訳・副訳）と、分解テーブルの語形
- 30_Grammar/{言語}/*.md → 文法の用例。見出しの名前で目次に振り分け、振り分けられないものは未分類へ。概要と自分のメモはメモへ
- 20_Roots/*.md         → 語根（意味・語源・関連語）と、それを含む語
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core.i18n import t as _t
from core.config_loader import LanguageConfig, Settings
from core.grammar_book import load_catalog
from core.llm_analyzer import root_key
from core.quiz import Quiz
from core.store import (
    Store,
    add_form,
    add_grammar_example,
    add_occurrence,
    add_quiz,
    add_root_word,
    add_text,
    append_grammar_memo,
    upsert_root,
    upsert_word,
)
from core.vocab import lemma_head, word_key

_FM_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
_LINK = re.compile(r"\[\[([^\]|]+)(?:\\?\|([^\]]+))?\]\]")


class VaultImportError(Exception):
    pass


@dataclass
class ImportReport:
    counts: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)  # 読めなかったファイル

    def add(self, k: str, n: int = 1) -> None:
        self.counts[k] = self.counts.get(k, 0) + n


# ---------------------------------------------------------------------------
# ノートの読み取り
# ---------------------------------------------------------------------------
def _read(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc).replace("\r\n", "\n")
        except UnicodeDecodeError:
            continue
    return None


def _split(text: str) -> tuple[dict, str]:
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        fm = {}
    return (fm if isinstance(fm, dict) else {}), text[m.end():]


def _sections(body: str) -> tuple[str, dict[str, str]]:
    """本文を「## 見出し」ごとに分ける。Returns: (最初の見出しより前, {見出し: 中身})"""
    parts = re.split(r"^##[ \t]+(.+?)[ \t]*$", body, flags=re.M)
    out: dict[str, str] = {}
    for i in range(1, len(parts) - 1, 2):
        out[parts[i].strip()] = out.get(parts[i].strip(), "") + parts[i + 1]
    return parts[0], out


def _link_title(s: str) -> str:
    m = _LINK.search(s or "")
    if not m:
        return ""
    return (m.group(2) or m.group(1).rsplit("/", 1)[-1]).strip()


def _plain(s: str) -> str:
    """表のセルから Markdown の装飾とリンクを外す。"""
    s = _LINK.sub(lambda m: (m.group(2) or m.group(1).rsplit("/", 1)[-1]), s or "")
    s = s.replace("\\|", "|").replace("<br>", " ")
    return re.sub(r"\*+", "", s).strip()


def _leftover(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _date(v) -> str:
    return str(v or "")[:10]


def _notes(d: Path, lang_key: str) -> list[Path]:
    """言語別フォルダーのノートと、言語別フォルダーを導入する前の形式（直下・フロントマターに language）のノート。"""
    out = sorted((d / lang_key).glob("*.md")) if (d / lang_key).is_dir() else []
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            t = _read(p)
            if t and str(_split(t)[0].get("language") or "") == lang_key:
                out.append(p)
    return out


# ---------------------------------------------------------------------------
# 種類ごとの取り込み
# ---------------------------------------------------------------------------
def _words(db, vault: Path, s: Settings, lang: LanguageConfig, rep: ImportReport) -> None:
    lk = lang.language_name
    heading = s.headings.word_occurrences
    d = vault / s.words_dir / lk
    for p in sorted(d.glob("*.md")) if d.is_dir() else []:
        text = _read(p)
        if text is None:
            rep.skipped.append(str(p.relative_to(vault)))
            continue
        fm, body = _split(text)
        lemma = str(fm.get("lemma") or p.stem)
        key = word_key(lemma, lang)
        if not key:
            continue
        head, secs = _sections(body)
        memo_parts = [ln for ln in head.splitlines()
                      if ln.strip() and not ln.startswith("# ") and not ln.startswith("**意味:**")]
        memo_parts += [f"## {h}\n{v.strip()}" for h, v in secs.items() if h != heading and v.strip()]
        try:
            no = int(fm.get("no") or 0)
        except (TypeError, ValueError):
            no = 0
        wid, created = upsert_word(
            db, lang=lk, key=key, lemma=lemma, no=no,
            status="known" if str(fm.get("status") or "").strip() == "known" else "learning",
            pos=str(fm.get("pos") or ""), meaning=str(fm.get("meaning") or ""), added=_date(fm.get("added")),
            memo=_leftover("\n".join(memo_parts)),
        )
        rep.add("words" if created else "words_existing")
        # 出現: 「- **語形**（文法） — 意味 · [[出典]]」と、その下の「  - *原文* — 訳」
        cur = None
        for ln in secs.get(heading, "").splitlines():
            m = re.match(r"^- \*\*(.+?)\*\*(.*)$", ln)
            if m:
                surf, rest = m.group(1), m.group(2)
                i = rest.rfind(" · ")
                link, head_ = (rest[i + 3:], rest[:i]) if i >= 0 else ("", rest)
                gram, _, meaning = head_.partition(" — ")
                gram = gram.strip()
                if gram.startswith("（") and gram.endswith("）"):
                    gram = gram[1:-1]
                cur = {"surface": surf, "grammar": gram, "meaning": meaning.strip(), "title": _link_title(link),
                       "sentence": "", "translation": ""}
                if add_occurrence(db, wid, title=cur["title"], surface=surf, grammar=gram, meaning=cur["meaning"],
                                  added=_date(fm.get("added"))):
                    rep.add("occurrences")
                continue
            m = re.match(r"^\s+- \*(.+?)\*(?: — (.*))?$", ln)
            if m and cur is not None and not cur["sentence"]:
                cur["sentence"], cur["translation"] = m.group(1).strip(), (m.group(2) or "").strip()
                db.execute("UPDATE occurrences SET sentence = ?, translation = ? WHERE word_id = ? AND title = ?"
                           " AND surface = ? AND sentence = ''",
                           (cur["sentence"], cur["translation"], wid, cur["title"], cur["surface"]))


def _quizzes(db, vault: Path, s: Settings, lang: LanguageConfig, rep: ImportReport) -> None:
    d = vault / s.tests_dir / lang.language_name
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            quiz = Quiz.model_validate_json(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rep.skipped.append(str(p.relative_to(vault)))
            continue
        if add_quiz(db, quiz):
            rep.add("quizzes")
            rep.add("attempts", len(quiz.attempts))


def _texts(db, vault: Path, s: Settings, lang: LanguageConfig, rep: ImportReport) -> None:
    lk = lang.language_name
    label_to_key = {c.label: c.key for c in lang.table_columns}
    for p in _notes(vault / s.texts_dir, lk):
        text = _read(p)
        if text is None:
            rep.skipped.append(str(p.relative_to(vault)))
            continue
        fm, body = _split(text)
        title = str(fm.get("source") or p.stem)
        _, secs = _sections(body)
        for h, sec in secs.items():
            if not h.startswith(lang.section_label):
                continue
            src, tr, subs, cur = [], [], [], None
            for ln in sec.splitlines():
                if not ln.startswith(">"):
                    if src or tr:
                        cur = "end"
                    continue
                if cur == "end":
                    break
                c = ln[1:].lstrip()
                m = re.match(r"^\*\*(.+?):\*\*\s?(.*)$", c)
                if m and m.group(1) == "訳":
                    cur = "tr"
                    tr.append(m.group(2))
                elif m and cur in ("tr", "sub"):
                    cur = "sub"
                    subs.append([m.group(1), m.group(2)])
                elif cur == "tr":
                    tr.append(c)
                elif cur == "sub":
                    subs[-1][1] += "\n" + c
                else:
                    src.append(c)
            source = "\n".join(src).strip()
            if not source:
                continue
            text_id, added = add_text(db, lang=lk, title=title, source=source, translation="\n".join(tr).strip(),
                                      subs=subs, created=_date(fm.get("updated")) or "", origin="vault")
            if not added:
                continue
            rep.add("texts")
            # 分解テーブルの語形（変化の型は分からないので、受動態・接続法などの表にだけ並ぶ）
            rows = [ln for ln in sec.splitlines() if ln.startswith("|")]
            if len(rows) < 3:
                continue
            header = [label_to_key.get(_plain(c), "") for c in re.split(r"(?<!\\)\|", rows[0])[1:-1]]
            for r in rows[2:]:
                cells = dict(zip(header, (_plain(c) for c in re.split(r"(?<!\\)\|", r)[1:-1])))
                surf = cells.get(lang.surface_column, "")
                lemma = lemma_head(re.sub(r"（.*$", "", cells.get(lang.lemma_column, "") or surf))
                if surf and lemma:
                    add_form(db, lang=lk, lemma=lemma, surface=surf, title=title,
                             grammar=cells.get(lang.grammar_column or "", "") if lang.grammar_column else "")
                    rep.add("forms")


def _grammar(db, vault: Path, s: Settings, lang: LanguageConfig, rep: ImportReport) -> None:
    lk = lang.language_name
    catalog = load_catalog(lk, localized=False)
    h = s.headings
    for p in _notes(vault / s.grammar_dir, lk):
        text = _read(p)
        if text is None:
            rep.skipped.append(str(p.relative_to(vault)))
            continue
        fm, body = _split(text)
        topic = str(fm.get("topic") or p.stem)
        item = catalog.match(topic) if catalog else ""
        head, secs = _sections(body)
        n = 0
        for ln in secs.get(h.grammar_examples, "").splitlines():
            m = re.match(r"^- (.*)$", ln.strip())
            if not m:
                continue
            rest = m.group(1)
            i = rest.rfind(" · ")
            link, main = (rest[i + 3:], rest[:i]) if i >= 0 else ("", rest)
            ex, _, expl = main.partition(" — ")
            ex = ex.strip().strip("*").strip()
            if ex == "（用例）":
                ex = ""
            if add_grammar_example(db, lang=lk, item=item, topic=topic, explanation=expl.strip(), example=ex,
                                   title=_link_title(link), added=_date(fm.get("updated"))):
                n += 1
        if n:
            rep.add("grammar", n)
        if n and not item:
            rep.add("grammar_unsorted", n)
        overview = secs.get(h.grammar_overview, "").strip()
        if overview == "（ここに文法事項の概要を書く）":
            overview = ""
        extra = [ln for ln in head.splitlines() if ln.strip() and not ln.startswith("# ")]
        extra += [f"## {k}\n{v.strip()}" for k, v in secs.items()
                  if k not in (h.grammar_overview, h.grammar_examples) and v.strip()]
        memo = _leftover("\n\n".join(x for x in [overview, "\n".join(extra)] if x))
        if memo:
            key = item or f"topic:{topic}"
            if append_grammar_memo(db, lang=lk, key=key, text=f"【{topic}】\n{memo}" if item else memo):
                rep.add("memos")


def _roots(db, vault: Path, s: Settings, languages: dict[str, LanguageConfig], code_to_lang: dict[str, str],
           rep: ImportReport) -> None:
    d = vault / s.roots_dir
    cog_labels = {lang.root_cognates.label for lang in languages.values()}
    for p in sorted(d.glob("*.md")) if d.is_dir() else []:
        text = _read(p)
        if text is None:
            rep.skipped.append(str(p.relative_to(vault)))
            continue
        fm, body = _split(text)
        root = str(fm.get("root") or p.stem)
        langs = [str(x) for x in (fm.get("languages") or ([fm["language"]] if fm.get("language") else []))]
        langs = [lk for lk in langs if lk in languages] or [next(iter(languages))]
        head, secs = _sections(body)
        meaning = next((ln.split("**意味:**", 1)[1].strip() for ln in head.splitlines() if "**意味:**" in ln), "")
        origin = next((ln.split("**語源:**", 1)[1].strip() for ln in head.splitlines() if "**語源:**" in ln), "")
        cognates = [ln.strip()[2:].strip() for k, v in secs.items() if k in cog_labels
                    for ln in v.splitlines() if ln.strip().startswith("- ")]
        memo_lines = [ln for ln in head.splitlines() if ln.strip() and not ln.startswith("# ")
                      and "**意味:**" not in ln and "**語源:**" not in ln]
        memo_lines += [f"## {k}\n{v.strip()}" for k, v in secs.items()
                       if k not in cog_labels and k != s.headings.root_examples and v.strip()]
        if not db.execute("SELECT 1 FROM roots WHERE key = ?", (root_key(root),)).fetchone():
            rep.add("roots")
        rid = upsert_root(db, root=root, lang=langs[0], meaning=meaning, origin=origin, cognates=cognates,
                          memo=_leftover("\n".join(memo_lines)))
        for ln in secs.get(s.headings.root_examples, "").splitlines():
            m = re.match(r"^- (?:`([^`]+)` )?\*\*(.+?)\*\*(.*)$", ln.strip())
            if not m:
                continue
            lk = code_to_lang.get(m.group(1) or "", langs[0])
            if lk not in languages:
                continue
            rest = m.group(3)
            i = rest.rfind(" · ")
            link, main = (rest[i + 3:], rest[:i]) if i >= 0 else ("", rest)
            surfs_part, _, mean = main.partition(" — ")
            surfs = [x.strip() for x in surfs_part.strip().strip("（）").split(",") if x.strip()]
            lemma = m.group(2).strip()
            add_root_word(db, rid, lang=lk, lemma=lemma, key=word_key(lemma, languages[lk]), meaning=mean.strip(),
                          surfaces=surfs, title=_link_title(link))


# ---------------------------------------------------------------------------
def import_vault(vault_root: str, settings: Settings, store: Store, languages: dict[str, LanguageConfig],
                 code_to_lang: dict[str, str] | None = None) -> ImportReport:
    """Vault を取り込む。Raises: VaultImportError（Vault が見つからない）"""
    vault = Path(vault_root or "").expanduser()
    if not vault_root or not vault.is_dir():
        raise VaultImportError(_t("err.vault_missing", path=vault_root or "—"))
    rep = ImportReport()
    with store.transaction() as db:
        for lang in languages.values():
            _words(db, vault, settings, lang, rep)
            _quizzes(db, vault, settings, lang, rep)
            _texts(db, vault, settings, lang, rep)
            _grammar(db, vault, settings, lang, rep)
        _roots(db, vault, settings, languages, code_to_lang or {}, rep)
    return rep

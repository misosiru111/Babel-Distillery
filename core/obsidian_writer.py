"""Obsidian Vault への Markdown 生成・追記・重複チェック・リンク整形。

書き込みは 2 段階で行う:
  1. plan_stack()  … 既存ファイルを読み、書き込み後の内容を計算して FileChange のリストを返す（副作用なし）
  2. apply_plan()  … 計画時から既存ファイルが変わっていないことを確認してから、アトミックに書き込む

既存ノートは絶対に上書きで消さない。フロントマターの解析に失敗した場合は
フロントマターに触れず、本文の末尾 / 該当セクションへの追記のみを行う。
"""

from __future__ import annotations

import datetime as dt
import difflib
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml

from core.config_loader import LanguageConfig, Settings
from core.llm_analyzer import AnalysisResult

if TYPE_CHECKING:
    from core.vocab import WordEntry

# ---------------------------------------------------------------------------
# ファイル名サニタイズ
# ---------------------------------------------------------------------------
# OS で使えない文字 + Obsidian のリンクで問題になる文字
_FORBIDDEN = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f\x7f]')
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
MAX_NAME_LEN = 120


def sanitize_filename(name: str, fallback: str = "untitled") -> str:
    """ファイル名（拡張子なし）として安全な文字列にする。Obsidian のリンク名としてもそのまま使える。"""
    s = _FORBIDDEN.sub(" ", name or "")
    s = re.sub(r"\s+", " ", s).strip().strip(".").strip()
    if not s:
        s = fallback
    if s.upper().split(".")[0] in _WIN_RESERVED:
        s = s + "_"
    if len(s) > MAX_NAME_LEN:
        s = s[:MAX_NAME_LEN].rstrip(" .")
    return s


def wikilink(name: str) -> str:
    """フォルダを問わず一意な名前（語根ノートなど）へのリンク。"""
    return f"[[{sanitize_filename(name)}]]"


def pathlink(subdir: str, name: str) -> str:
    """言語別フォルダ内のノートへのリンク。別言語に同名ノートがあっても取り違えないようパスを含める。"""
    stem = sanitize_filename(name)
    return f"[[{subdir}/{stem}|{stem}]]"


def texts_subdir(settings: Settings, lang_key: str) -> str:
    return f"{settings.texts_dir}/{lang_key}"


def grammar_subdir(settings: Settings, lang_key: str) -> str:
    return f"{settings.grammar_dir}/{lang_key}"


def words_subdir(settings: Settings, lang_key: str) -> str:
    return f"{settings.words_dir}/{lang_key}"


def tests_subdir(settings: Settings, lang_key: str) -> str:
    return f"{settings.tests_dir}/{lang_key}"


def _text_links(settings: Settings, lang_key: str, title: str) -> tuple[str, ...]:
    """テキストノートへのリンクの表記ゆれ（新しいパス付きと、旧構造の名前だけのもの）。"""
    return (pathlink(texts_subdir(settings, lang_key), title), wikilink(title))


# ---------------------------------------------------------------------------
# ファイル I/O
# ---------------------------------------------------------------------------
@dataclass
class _FileState:
    exists: bool
    text: str = ""
    crlf: bool = False
    error: str | None = None


def _read(path: Path) -> _FileState:
    if not path.exists():
        return _FileState(exists=False)
    try:
        raw = path.read_bytes()
    except OSError as e:
        return _FileState(exists=True, error=f"読み込みに失敗しました: {e}")
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return _FileState(exists=True, error="文字コードを判別できません（UTF-8 で保存し直してください）")
    crlf = b"\r\n" in raw
    return _FileState(exists=True, text=text.replace("\r\n", "\n"), crlf=crlf)


def _atomic_write(path: Path, text: str, crlf: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\n", "\r\n") if crlf else text
    fd, tmp = tempfile.mkstemp(prefix=".stacker-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# フロントマター
# ---------------------------------------------------------------------------
_FM_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)


@dataclass
class _Doc:
    fm: dict | None  # 解析成功時の dict。フロントマター無しは {}、解析失敗は None
    fm_raw: str  # 元のフロントマターブロック（--- を含む）。無ければ ""
    body: str


def _split(text: str) -> _Doc:
    m = _FM_RE.match(text)
    if not m:
        return _Doc(fm={}, fm_raw="", body=text)
    try:
        data = yaml.safe_load(m.group(1))
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("not a mapping")
        return _Doc(fm=data, fm_raw=m.group(0), body=text[m.end():])
    except (yaml.YAMLError, ValueError):
        return _Doc(fm=None, fm_raw=m.group(0), body=text[m.end():])


def _dump_fm(fm: dict) -> str:
    dumped = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, default_flow_style=None, width=1000)
    return f"---\n{dumped}---\n"


def _join(doc: _Doc) -> str:
    if doc.fm is None:
        head = doc.fm_raw if doc.fm_raw.endswith("\n") else doc.fm_raw + "\n"
    elif doc.fm or doc.fm_raw:
        head = _dump_fm(doc.fm)
    else:
        head = ""
    return head + doc.body


def _as_list(v: Any) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        return [x.strip() for x in v.split(",")] if "," in v else [v]
    return [v]


def _merge_list(fm: dict, key: str, values: list[str]) -> list[str]:
    cur = [str(x) for x in _as_list(fm.get(key))]
    added = [v for v in values if v and v not in cur]
    fm[key] = cur + added
    return added


# ---------------------------------------------------------------------------
# 本文の操作
# ---------------------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def _ensure_trailing_newline(s: str) -> str:
    return s if s.endswith("\n") or not s else s + "\n"


def _append_block(body: str, block: str) -> str:
    body = body.rstrip("\n")
    return (body + "\n\n" if body else "") + block.rstrip("\n") + "\n"


def _section_bounds(body: str, heading: str) -> tuple[int, int] | None:
    """`## heading` セクションの (本文開始位置, 終了位置) を返す。"""
    m = re.search(rf"^##[ \t]+{re.escape(heading)}[ \t]*$", body, re.M)
    if not m:
        return None
    start = m.end()
    nxt = re.search(r"^#{1,2}[ \t]+\S", body[start:], re.M)
    end = start + nxt.start() if nxt else len(body)
    return start, end


def _section_text(body: str, heading: str) -> str:
    b = _section_bounds(body, heading)
    return body[b[0]:b[1]] if b else ""


def _append_to_section(body: str, heading: str, lines: list[str], before: str | None = None) -> str:
    """`## heading` セクション末尾に lines を追記する。

    セクションが無ければ作成する（before の見出しがあればその直前、無ければ本文末尾）。
    """
    if not lines:
        return body
    b = _section_bounds(body, heading)
    if b is None:
        block = f"## {heading}\n" + "\n".join(lines) + "\n"
        m = re.search(rf"^##[ \t]+{re.escape(before)}[ \t]*$", body, re.M) if before else None
        if m:
            return body[: m.start()] + block + "\n" + body[m.start():]
        return _append_block(body, block)
    start, end = b
    section = body[start:end].rstrip("\n")
    tail = body[end:]
    new_section = section + "\n" + "\n".join(lines) + "\n"
    if tail:
        new_section += "\n"
    return body[:start] + new_section + tail


# ---------------------------------------------------------------------------
# Markdown 生成
# ---------------------------------------------------------------------------
def _cell(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\r", "").replace("\n", "<br>").strip()


def _fmt(s: str, style: str) -> str:
    s = _cell(s)
    if not s:
        return ""
    if style == "bold":
        return f"**{s}**"
    if style == "italic":
        return f"*{s}*"
    return s


def render_table(result: AnalysisResult, lang: LanguageConfig, word_links: dict[int, str] | None = None) -> str:
    """分解テーブル。word_links（語の通し番号 → 単語ノートのパス）があれば辞書形をリンクにする。"""
    cols = lang.table_columns
    lemma_col = lang.lemma_column
    lines = [
        "| " + " | ".join(_cell(c.label) for c in cols) + " |",
        "| " + " | ".join(":---" for _ in cols) + " |",
    ]
    for i, t in enumerate(result.tokens):
        cells = []
        for c in cols:
            raw = t.cells.get(c.key, "")
            if c.key == lemma_col and word_links and i in word_links and raw.strip():
                # 表の中のリンクは別名の | を \| にエスケープする（_cell が行う）
                raw = f"[[{word_links[i]}|{raw.strip()}]]"
            v = _fmt(raw, c.format)
            if c.root_links and t.roots:
                links = "、".join(wikilink(r) for r in t.roots)
                v = f"{v}（{links}）" if v else links
            cells.append(v)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _quote(text: str) -> list[str]:
    return [f"> {ln}".rstrip() for ln in (text or "").strip().splitlines()]


def render_text_section(
    n: int | str, source_text: str, result: AnalysisResult, lang: LanguageConfig, settings: Settings,
    sub_labels: dict[str, str] | None = None, word_links: dict[int, str] | None = None,
) -> str:
    """テキストノートの 1 セクション。sub_labels は副訳の言語キー → 見出し（例: english → 英訳）。"""
    out = [f"## {lang.section_label} {n}"]
    out += _quote(source_text)
    tr = (result.translation or "").strip().splitlines() or [""]
    out.append(f"> **訳:** {tr[0]}".rstrip())
    out += [f"> {ln}".rstrip() for ln in tr[1:]]
    for st in result.sub_translations:
        lines = st.text.strip().splitlines()
        if not lines:
            continue
        label = (sub_labels or {}).get(st.language, st.language)
        out.append(f"> **{label}:** {lines[0]}".rstrip())
        out += [f"> {ln}".rstrip() for ln in lines[1:]]
    out.append("")
    if result.tokens:
        out.append(render_table(result, lang, word_links))
        out.append("")
    if result.grammar_points:
        out.append(f"### {settings.headings.grammar_memo}")
        for g in result.grammar_points:
            ex = f"*{g.example.strip()}* — " if g.example.strip() else ""
            link = pathlink(grammar_subdir(settings, lang.language_name), g.topic)
            out.append(f"- {ex}{g.explanation.strip()}（関連リンク: {link}）")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# 計画
# ---------------------------------------------------------------------------
ChangeStatus = Literal["create", "update", "unchanged", "skip", "error"]


@dataclass
class FileChange:
    kind: Literal["text", "root", "grammar", "word"]
    name: str
    path: Path
    rel_path: str
    status: ChangeStatus
    before: str = ""
    after: str = ""
    crlf: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def will_write(self) -> bool:
        return self.status in ("create", "update")

    def diff(self) -> str:
        return "".join(
            difflib.unified_diff(
                self.before.splitlines(keepends=True),
                self.after.splitlines(keepends=True),
                fromfile=f"a/{self.rel_path}",
                tofile=f"b/{self.rel_path}",
                n=2,
            )
        )

    def line_stats(self) -> tuple[int, int]:
        added = removed = 0
        for ln in self.diff().splitlines():
            if ln.startswith("+") and not ln.startswith("+++"):
                added += 1
            elif ln.startswith("-") and not ln.startswith("---"):
                removed += 1
        return added, removed


@dataclass
class StackPlan:
    changes: list[FileChange]
    warnings: list[str] = field(default_factory=list)

    @property
    def writable(self) -> list[FileChange]:
        return [c for c in self.changes if c.will_write]


class VaultError(Exception):
    pass


def resolve_vault(vault_root: str) -> Path:
    if not (vault_root or "").strip():
        raise VaultError("Obsidian Vault のパスが設定されていません。")
    p = Path(os.path.expandvars(os.path.expanduser(vault_root.strip().strip('"')))).resolve()
    if not p.exists():
        raise VaultError(f"Vault が見つかりません: {p}")
    if not p.is_dir():
        raise VaultError(f"Vault のパスがディレクトリではありません: {p}")
    return p


def _note_path(vault: Path, subdir: str, name: str) -> tuple[Path, str]:
    stem = sanitize_filename(name)
    path = (vault / subdir / f"{stem}.md").resolve()
    if vault not in path.parents:
        raise VaultError(f"Vault 外への書き込みは許可されていません: {path}")
    return path, f"{subdir}/{stem}.md"


def list_text_notes(vault_root: str, settings: Settings, lang_key: str) -> list[str]:
    try:
        vault = resolve_vault(vault_root)
    except VaultError:
        return []
    d = vault / texts_subdir(settings, lang_key)
    if not d.is_dir():
        return []
    return sorted((p.stem for p in d.glob("*.md")), key=str.lower)


def note_exists(vault_root: str, subdir: str, name: str) -> bool | None:
    """存在すれば True / 無ければ False / Vault 未設定なら None。"""
    try:
        vault = resolve_vault(vault_root)
        return _note_path(vault, subdir, name)[0].exists()
    except VaultError:
        return None


def _plan_text(
    vault: Path, title: str, source_text: str, result: AnalysisResult, lang: LanguageConfig,
    settings: Settings, today: dt.date, allow_duplicate: bool, sub_labels: dict[str, str],
    word_links: dict[int, str] | None = None,
) -> FileChange:
    path, rel = _note_path(vault, texts_subdir(settings, lang.language_name), title)
    st = _read(path)
    ch = FileChange("text", title, path, rel, "create", before=st.text, crlf=st.crlf)
    if st.error:
        ch.status, ch.notes = "error", [st.error]
        return ch

    if not st.exists:
        fm = {
            "type": "text",
            "language": lang.language_name,
            "source": title,
            "updated": today,
            "tags": list(lang.tags),
        }
        body = f"# {title}\n\n" + render_text_section(1, source_text, result, lang, settings, sub_labels, word_links)
        ch.after = _dump_fm(fm) + body
        ch.notes.append(f"{lang.section_label} 1 を作成")
        return ch

    doc = _split(st.text)
    # 重複チェック: 同じ原文の引用ブロックがすでにあればスキップ
    if not allow_duplicate and _norm(source_text) in _existing_sources(doc.body):
        ch.status, ch.after = "skip", st.text
        ch.notes.append("同じ原文がすでにこのノートに存在するため追記しませんでした")
        return ch

    nums = [int(x) for x in re.findall(r"^##[ \t]+\S+[ \t]+(\d+)[ \t]*$", doc.body, re.M)]
    n = max(nums) + 1 if nums else 1
    doc.body = _append_block(doc.body, render_text_section(n, source_text, result, lang, settings, sub_labels, word_links))
    if doc.fm is None:
        ch.notes.append("フロントマターを解析できなかったため、フロントマターは変更せず本文のみ追記しました")
    else:
        doc.fm["updated"] = today
        _merge_list(doc.fm, "tags", list(lang.tags))
    ch.status = "update"
    ch.after = _join(doc)
    ch.notes.append(f"{lang.section_label} {n} を追記")
    return ch


def _existing_sources(body: str) -> set[str]:
    """ノート内の各引用ブロックについて「訳」より前の原文部分を正規化して返す。"""
    found: set[str] = set()
    buf: list[str] = []

    def flush() -> None:
        if buf:
            found.add(_norm("".join(buf)))
            buf.clear()

    in_translation = False
    for ln in body.splitlines():
        if ln.startswith(">"):
            content = ln[1:].lstrip()
            if content.startswith("**訳"):
                flush()
                in_translation = True  # 引用ブロックの残り（訳の続き）は無視
            elif not in_translation:
                buf.append(content)
        else:
            flush()
            in_translation = False
    flush()
    found.discard("")
    return found


def _cognate_key(entry: str) -> str:
    """「ventilate（換気する）」→ "ventilate"（重複判定用）。"""
    head = re.split(r"[（(—:：]", entry, maxsplit=1)[0]
    return _norm(head.strip("-*• "))


def _cognate_line(entry: str) -> str:
    return f"- {_cell(entry)}"


def _root_example_line(word: str, surfaces: list[str], meaning: str, link: str, code: str) -> str:
    sf = [s for s in surfaces if s and s != word]
    surf = f"（{', '.join(sf)}）" if sf else ""
    mean = f" — {_cell(meaning)}" if meaning else ""
    tag = f"`{code}` " if code else ""
    return f"- {tag}**{_cell(word)}**{surf}{mean} · {link}"


def _merge_languages(fm: dict, lang_key: str) -> bool:
    """語根ノートは言語共有。旧形式の language: を languages: [..] に移し、今回の言語を加える。"""
    langs = [str(x) for x in _as_list(fm.get("languages"))]
    legacy = fm.pop("language", None)
    changed = legacy is not None
    if legacy and str(legacy) not in langs:
        langs.insert(0, str(legacy))
    if lang_key not in langs:
        langs.append(lang_key)
        changed = True
    fm["languages"] = langs
    return changed


def _plan_roots(
    vault: Path, title: str, result: AnalysisResult, lang: LanguageConfig, settings: Settings, today: dt.date,
    lang_code: str,
) -> list[FileChange]:
    cols = [c.key for c in lang.table_columns]
    lemma_key = "lemma" if "lemma" in cols else cols[0]
    surface_key = "surface" if "surface" in cols else cols[0]
    meaning_key = lang.root_link_column or cols[-1]
    heading = settings.headings.root_examples
    cog_heading = lang.root_cognates.label
    links = _text_links(settings, lang.language_name, title)
    link = links[0]

    changes: list[FileChange] = []
    for r in result.roots:
        path, rel = _note_path(vault, settings.roots_dir, r.root)
        st = _read(path)
        ch = FileChange("root", r.root, path, rel, "create", before=st.text, crlf=st.crlf)
        if st.error:
            ch.status, ch.notes = "error", [st.error]
            changes.append(ch)
            continue

        # 語ごとの登場例（辞書形でまとめ、本文中の語形と意味を添える）
        words: dict[str, dict] = {}
        for t in result.tokens:
            if r.root not in t.roots:
                continue
            w = t.cells.get(lemma_key) or t.cells.get(surface_key, "")
            if not w:
                continue
            e = words.setdefault(w, {"surfaces": [], "meaning": t.cells.get(meaning_key, "")})
            s = t.cells.get(surface_key, "")
            if s and s not in e["surfaces"]:
                e["surfaces"].append(s)
        for w in r.derived_words:
            words.setdefault(w, {"surfaces": [], "meaning": ""})

        if not st.exists:
            fm = {
                "type": "root",
                "languages": [lang.language_name],
                "root": r.root,
                "aliases": list(words.keys()),
                "tags": [lang.language_name, "root"],
                "updated": today,
            }
            body = [f"# {r.root}", ""]
            if r.meaning:
                body.append(f"**意味:** {r.meaning}")
            if r.origin:
                body.append(f"**語源:** {r.origin}")
            if r.meaning or r.origin:
                body.append("")
            if r.cognates:
                body.append(f"## {cog_heading}")
                body += [_cognate_line(c) for c in r.cognates]
                body.append("")
            body.append(f"## {heading}")
            body += [_root_example_line(w, e["surfaces"], e["meaning"], link, lang_code) for w, e in words.items()]
            ch.after = _dump_fm(fm) + "\n".join(body) + "\n"
            ch.notes.append(f"{len(words)} 語を登録" + (f" · {cog_heading} {len(r.cognates)} 語" if r.cognates else ""))
            changes.append(ch)
            continue

        doc = _split(st.text)
        section = _section_text(doc.body, heading)
        new_lines = []
        for w, e in words.items():
            dup = any(f"**{_cell(w)}**" in ln and any(x in ln for x in links) for ln in section.splitlines())
            if not dup:
                new_lines.append(_root_example_line(w, e["surfaces"], e["meaning"], link, lang_code))
        cog_section = _section_text(doc.body, cog_heading)
        known = {_cognate_key(ln) for ln in cog_section.splitlines() if ln.strip().startswith("-")}
        new_cogs: list[str] = []
        for c in r.cognates:
            k = _cognate_key(c)
            if k and k not in known:
                known.add(k)
                new_cogs.append(_cognate_line(c))
        added_aliases: list[str] = []
        lang_changed = False
        if doc.fm is not None:
            added_aliases = _merge_list(doc.fm, "aliases", list(words.keys()))
            lang_changed = _merge_languages(doc.fm, lang.language_name)
            if _merge_list(doc.fm, "tags", [lang.language_name]):
                lang_changed = True
        else:
            ch.notes.append("フロントマターを解析できなかったため aliases は更新していません")

        if not new_lines and not added_aliases and not new_cogs and not lang_changed:
            ch.status, ch.after = "unchanged", st.text
            ch.notes.append("登場例・関連語・aliases はすべて登録済み")
            changes.append(ch)
            continue

        if doc.fm is not None:
            doc.fm["updated"] = today
        doc.body = _append_to_section(doc.body, cog_heading, new_cogs, before=heading)
        doc.body = _append_to_section(doc.body, heading, new_lines)
        ch.status, ch.after = "update", _join(doc)
        if new_cogs:
            ch.notes.append(f"{cog_heading} +{len(new_cogs)}")
        if new_lines:
            ch.notes.append(f"登場例 +{len(new_lines)}")
        if added_aliases:
            ch.notes.append("aliases +" + ", ".join(added_aliases))
        if lang_changed and not (new_lines or new_cogs or added_aliases):
            ch.notes.append("languages を更新")
        changes.append(ch)
    return changes


def _plan_grammar(
    vault: Path, title: str, result: AnalysisResult, lang: LanguageConfig, settings: Settings, today: dt.date
) -> list[FileChange]:
    h = settings.headings
    links = _text_links(settings, lang.language_name, title)
    link = links[0]
    changes: list[FileChange] = []
    for g in result.grammar_points:
        path, rel = _note_path(vault, grammar_subdir(settings, lang.language_name), g.topic)
        st = _read(path)
        ch = FileChange("grammar", g.topic, path, rel, "create", before=st.text, crlf=st.crlf)
        if st.error:
            ch.status, ch.notes = "error", [st.error]
            changes.append(ch)
            continue

        ex = _cell(g.example) or "（用例）"
        expl = f" — {_cell(g.explanation)}" if g.explanation else ""
        line = f"- *{ex}*{expl} · {link}"

        if not st.exists:
            fm = {
                "type": "grammar",
                "language": lang.language_name,
                "topic": g.topic,
                "tags": [lang.language_name, "grammar"],
                "updated": today,
            }
            body = [
                f"# {g.topic}",
                "",
                f"## {h.grammar_overview}",
                g.explanation or "（ここに文法事項の概要を書く）",
                "",
                f"## {h.grammar_examples}",
                line,
            ]
            ch.after = _dump_fm(fm) + "\n".join(body) + "\n"
            ch.notes.append("テンプレートを作成し用例を登録")
            changes.append(ch)
            continue

        doc = _split(st.text)
        section = _section_text(doc.body, h.grammar_examples)
        dup = any(
            _norm(g.example) and _norm(g.example) in _norm(ln) and any(x in ln for x in links)
            for ln in section.splitlines()
        )
        if dup:
            ch.status, ch.after = "unchanged", st.text
            ch.notes.append("同じ用例が登録済み")
            changes.append(ch)
            continue
        if doc.fm is not None:
            doc.fm["updated"] = today
            _merge_list(doc.fm, "tags", [lang.language_name])
        else:
            ch.notes.append("フロントマターを解析できなかったため本文のみ追記しました")
        doc.body = _append_to_section(doc.body, h.grammar_examples, [line])
        ch.status, ch.after = "update", _join(doc)
        ch.notes.append("用例 +1")
        changes.append(ch)
    return changes


def _word_lines(e: WordEntry, link: str) -> list[str]:
    surf = ", ".join(e.surfaces) or e.lemma
    gram = f"（{_cell(e.grammar)}）" if e.grammar else ""
    mean = f" — {_cell(e.meaning)}" if e.meaning else ""
    lines = [f"- **{_cell(surf)}**{gram}{mean} · {link}"]
    for src, tr in e.contexts[:1]:
        lines.append(f"  - *{_cell(src)}*" + (f" — {_cell(tr)}" if tr else ""))
    return lines


def _plan_words(
    vault: Path, title: str, entries: list[WordEntry], lang: LanguageConfig, settings: Settings, today: dt.date
) -> list[FileChange]:
    """単語ノート: 新出語・既知語は作成、既存の語は「出現」に今回のテキストを追記。"""
    heading = settings.headings.word_occurrences
    links = _text_links(settings, lang.language_name, title)
    sub = words_subdir(settings, lang.language_name)
    changes: list[FileChange] = []
    for e in entries:
        path, rel = _note_path(vault, sub, e.stem)
        st = _read(path)
        ch = FileChange("word", e.lemma, path, rel, "create", before=st.text, crlf=st.crlf)
        if st.error:
            ch.status, ch.notes = "error", [st.error]
            changes.append(ch)
            continue
        lines = _word_lines(e, links[0])
        if not st.exists:
            if e.action not in ("new", "known"):
                continue  # 索引にあったのにファイルが消えている: 何もしない
            fm = {
                "type": "word",
                "language": lang.language_name,
                "lemma": e.lemma,
                "no": e.no,
                "status": "learning" if e.action == "new" else "known",
                "pos": e.pos,
                "meaning": e.meaning,
                "added": today,
                "tags": [lang.language_name, "word"],
            }
            body = [f"# {e.lemma}", ""]
            if e.meaning:
                body += [f"**意味:** {e.meaning}", ""]
            body += [f"## {heading}", *lines]
            ch.after = _dump_fm(fm) + "\n".join(body) + "\n"
            ch.notes.append("新出単語として登録" if e.action == "new" else "既知の語として登録")
            changes.append(ch)
            continue

        doc = _split(st.text)
        section = _section_text(doc.body, heading)
        first = f"**{_cell(e.surfaces[0])}" if e.surfaces else f"**{_cell(e.lemma)}"
        dup = any(first in ln and any(x in ln for x in links) for ln in section.splitlines())
        relearn = e.action == "relearn" and doc.fm is not None and doc.fm.get("status") == "known"
        if dup and not relearn:
            continue  # 変更なしの単語ノートは一覧に出さない
        if relearn:
            doc.fm["status"] = "learning"
            ch.notes.append("既知 → 学習中")
        if not dup:
            doc.body = _append_to_section(doc.body, heading, lines)
            ch.notes.append("出現 +1")
        ch.status, ch.after = "update", _join(doc)
        changes.append(ch)
    return changes


def plan_stack(
    vault_root: str,
    settings: Settings,
    lang: LanguageConfig,
    title: str,
    source_text: str,
    result: AnalysisResult,
    *,
    allow_duplicate: bool = False,
    today: dt.date | None = None,
    lang_code: str = "",
    sub_labels: dict[str, str] | None = None,
    words: list[WordEntry] | None = None,
) -> StackPlan:
    """書き込み計画を作る（ファイルには一切書き込まない）。

    words: 単語ノートに反映する語（core.vocab.collect_entries）。辞書形のリンクにも使う。
    """
    vault = resolve_vault(vault_root)
    if not sanitize_filename(title, fallback=""):
        raise VaultError("テキストノート名が空です。サイドバーで出力先ノート名を指定してください。")
    today = today or dt.date.today()
    warnings: list[str] = []
    if sanitize_filename(title) != title.strip():
        warnings.append(f"ノート名に使えない文字を置換しました: 「{title}」→「{sanitize_filename(title)}」")

    sub = words_subdir(settings, lang.language_name)
    links = {i: f"{sub}/{e.stem}" for e in (words or []) for i in e.token_ids}
    changes = [_plan_text(vault, title.strip(), source_text, result, lang, settings, today, allow_duplicate,
                          sub_labels or {}, links)]
    text_skipped = changes[0].status == "skip"
    changes += _plan_roots(vault, sanitize_filename(title), result, lang, settings, today, lang_code)
    changes += _plan_grammar(vault, sanitize_filename(title), result, lang, settings, today)
    if words and not text_skipped:
        changes += _plan_words(vault, sanitize_filename(title), words, lang, settings, today)

    # 同じファイルに複数の変更が向かう（サニタイズ後に名前が衝突）場合は後者をスキップ
    seen: set[Path] = set()
    for c in changes:
        if c.path in seen and c.will_write:
            c.status = "skip"
            c.notes.append("ファイル名が他の項目と衝突したためスキップ")
        seen.add(c.path)
    for c in changes:
        c.after = _ensure_trailing_newline(c.after) if c.will_write else c.after
    return StackPlan(changes=changes, warnings=warnings)


@dataclass
class ApplyResult:
    change: FileChange
    ok: bool
    message: str = ""


def apply_plan(plan: StackPlan) -> list[ApplyResult]:
    """計画を書き込む。計画後に外部で変更されたファイルは書き込まない。"""
    results: list[ApplyResult] = []
    for c in plan.changes:
        if not c.will_write:
            results.append(ApplyResult(c, True, "変更なし"))
            continue
        current = _read(c.path)
        if current.error:
            results.append(ApplyResult(c, False, current.error))
            continue
        if (c.status == "create" and current.exists) or (c.status == "update" and current.text != c.before):
            results.append(ApplyResult(c, False, "計画後にファイルが変更されたため書き込みを中止しました（再実行してください）"))
            continue
        try:
            _atomic_write(c.path, c.after, c.crlf)
            results.append(ApplyResult(c, True, "作成" if c.status == "create" else "追記"))
        except OSError as e:
            results.append(ApplyResult(c, False, f"書き込みに失敗しました: {e}"))
    return results


# ---------------------------------------------------------------------------
# 旧構造（言語フォルダなし）からの移行
# ---------------------------------------------------------------------------
@dataclass
class MigrationItem:
    src: Path
    rel_src: str
    action: Literal["move", "frontmatter", "skip"]
    dst: Path | None = None
    rel_dst: str = ""
    note: str = ""


def find_legacy_notes(vault_root: str, settings: Settings) -> list[MigrationItem]:
    """10_Texts / 30_Grammar 直下のノート（→ 言語別フォルダへ移動）と、
    language: を持つ語根ノート（→ languages: へ書き換え）を探す。"""
    try:
        vault = resolve_vault(vault_root)
    except VaultError:
        return []
    items: list[MigrationItem] = []
    for base in (settings.texts_dir, settings.grammar_dir):
        d = vault / base
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            st = _read(p)
            doc = _split(st.text) if not st.error else None
            lang_key = str((doc.fm or {}).get("language") or "").strip() if doc else ""
            rel = f"{base}/{p.name}"
            if not lang_key or sanitize_filename(lang_key) != lang_key:
                items.append(MigrationItem(p, rel, "skip", note="フロントマターに language がないため移動できません"))
                continue
            dst = d / lang_key / p.name
            if dst.exists():
                items.append(MigrationItem(p, rel, "skip", note=f"{base}/{lang_key}/{p.name} がすでにあります"))
                continue
            items.append(MigrationItem(p, rel, "move", dst, f"{base}/{lang_key}/{p.name}"))
    d = vault / settings.roots_dir
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            st = _read(p)
            if st.error:
                continue
            doc = _split(st.text)
            if doc.fm is not None and "language" in doc.fm:
                items.append(MigrationItem(p, f"{settings.roots_dir}/{p.name}", "frontmatter",
                                           note="language: → languages: [..]"))
    return items


def migrate_legacy(items: list[MigrationItem]) -> list[tuple[MigrationItem, bool, str]]:
    results: list[tuple[MigrationItem, bool, str]] = []
    for it in items:
        try:
            if it.action == "move" and it.dst is not None:
                if it.dst.exists():
                    results.append((it, False, "移動先がすでにあります"))
                    continue
                it.dst.parent.mkdir(parents=True, exist_ok=True)
                it.src.rename(it.dst)
                results.append((it, True, f"→ {it.rel_dst}"))
            elif it.action == "frontmatter":
                st = _read(it.src)
                doc = _split(st.text)
                if st.error or doc.fm is None:
                    results.append((it, False, st.error or "フロントマターを解析できません"))
                    continue
                legacy = doc.fm.get("language")
                _merge_languages(doc.fm, str(legacy))
                _atomic_write(it.src, _join(doc), st.crlf)
                results.append((it, True, "languages に変換"))
            else:
                results.append((it, False, it.note))
        except OSError as e:
            results.append((it, False, f"失敗: {e}"))
    return results

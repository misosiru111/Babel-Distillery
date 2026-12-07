"""文法の目次（data/grammar/{言語}.yaml）。

解析で見つかった文法事項は目次の見出し（item）に、語形変化する語は変化の型（paradigm）に振り分けて保存し、
「文法」画面では見出しごとに概要・変化表・自分が出会った用例と語形を並べる。
目次のない言語は、解析で付いた名前（topic）ごとにまとめる。
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import yaml

from core import i18n

GRAMMAR_DIR = Path(__file__).resolve().parent.parent / "data" / "grammar"
UNSORTED = ""  # 目次のどの見出しにも振り分けられなかったもの


@dataclass(frozen=True)
class Table:
    caption: str
    cols: tuple[str, ...]
    rows: tuple[tuple[str, tuple[str, ...]], ...]  # (行ラベル, セル)
    where: tuple[str, ...] = ()


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    chapter: str
    about: str = ""
    aliases: tuple[str, ...] = ()
    paradigm: bool = False
    tables: tuple[Table, ...] = ()


@dataclass(frozen=True)
class Catalog:
    language: str
    source: str
    chapters: tuple[tuple[str, tuple[Item, ...]], ...]
    terms: tuple[tuple[str, str], ...] = ()  # 変化表のラベルの語 → 表示言語での名前

    @property
    def term_map(self) -> dict[str, str]:
        return dict(self.terms)

    @property
    def features(self) -> list[str]:
        """変化表の照合に使う文法特徴の語（解析で各語に付ける候補。例: 主格・単数・1人称）。"""
        out: dict[str, None] = {}
        for it in self.items.values():
            for t in it.tables:
                for label in (*t.cols, *(r for r, _ in t.rows), *t.where):
                    for term in label.split():
                        for alt in term.split("/"):
                            head = alt.split("|")[0].strip()
                            if head:
                                out[head] = None
        return list(out)

    @property
    def items(self) -> dict[str, Item]:
        return {it.id: it for _, items in self.chapters for it in items}

    @property
    def paradigms(self) -> list[Item]:
        return [it for _, items in self.chapters for it in items if it.paradigm]

    def match(self, name: str) -> str:
        """名前（旧ノートの見出しや解析の topic）を目次の見出し id に振り分ける。見つからなければ ""。"""
        n = _key(name)
        if not n:
            return UNSORTED
        best, best_len = UNSORTED, 0
        for it in self.items.values():
            for cand in (it.title, re.split(r"[（(]", it.title)[0], *it.aliases):
                c = _key(cand)
                if not c:
                    continue
                if c == n:
                    return it.id
                # 部分一致は長い方を優先（「奪格」より「独立奪格」）。短すぎる語（ne・sī など）の部分一致は採らない
                if len(c) >= (3 if c.isascii() else 2) and (c in n or (len(n) >= 3 and n in c)) and len(c) > best_len:
                    best, best_len = it.id, len(c)
        return best


def _key(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").casefold()
    s = "".join(ch for ch in unicodedata.normalize("NFD", s) if not unicodedata.combining(ch))
    return re.sub(r"[\s・,、/／+＋()（）「」『』\-–—~〜:：.。]", "", s)


def _table(d: dict) -> Table:
    rows = []
    for r in d.get("rows") or []:
        r = [str(x) for x in r]
        rows.append((r[0], tuple(r[1:])))
    return Table(caption=str(d.get("caption") or ""), cols=tuple(str(c) for c in d.get("cols") or []),
                 rows=tuple(rows), where=tuple(str(w) for w in d.get("where") or []))


def _read(path: Path) -> dict:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


@lru_cache(maxsize=16)
def _load(path: str, mtime: float, overlays: tuple[tuple[str, float], ...]) -> Catalog | None:
    data = _read(Path(path))
    if not data:
        return None
    # 他の表示言語の見出しも、名前での振り分け（match）に使う
    extra: dict[str, list[str]] = {}
    for op, _ in overlays:
        for iid, v in ((_read(Path(op)).get("items") or {}).items()):
            if isinstance(v, dict) and v.get("title"):
                extra.setdefault(str(iid), []).append(str(v["title"]))
    chapters = []
    for ch in data.get("chapters") or []:
        title = str(ch.get("title") or "")
        items = tuple(
            Item(id=str(it["id"]), title=str(it.get("title") or it["id"]), chapter=title,
                 about=" ".join(str(it.get("about") or "").split()),
                 aliases=tuple(str(a) for a in [*(it.get("aliases") or []), *extra.get(str(it["id"]), [])]),
                 paradigm=bool(it.get("paradigm")), tables=tuple(_table(t) for t in it.get("tables") or []))
            for it in ch.get("items") or [] if it.get("id")
        )
        chapters.append((title, items))
    return Catalog(language=str(data.get("language") or ""), source=str(data.get("source") or ""),
                   chapters=tuple(chapters))


@lru_cache(maxsize=32)
def _localize(base: Catalog, path: str, mtime: float) -> Catalog:
    """表示言語の訳（data/grammar/{表示言語}/{言語}.yaml）を重ねる。訳のない見出しは元のまま。"""
    tr = _read(Path(path))
    chs = {str(k): str(v) for k, v in (tr.get("chapters") or {}).items()}
    its = tr.get("items") or {}
    chapters = []
    for ch, items in base.chapters:
        name = chs.get(ch, ch)
        out = []
        for it in items:
            v = its.get(it.id) or {}
            caps = [str(c) for c in v.get("captions") or []]
            tables = tuple(replace(t, caption=caps[i] if i < len(caps) and caps[i] else t.caption)
                           for i, t in enumerate(it.tables))
            out.append(replace(it, chapter=name, title=str(v.get("title") or it.title),
                               about=" ".join(str(v.get("about") or it.about).split()), tables=tables))
        chapters.append((name, tuple(out)))
    terms = tuple((str(k), str(v)) for k, v in (tr.get("terms") or {}).items())
    return replace(base, chapters=tuple(chapters), terms=terms, source=str(tr.get("source") or base.source))


def load_catalog(lang_key: str, *, localized: bool = True) -> Catalog | None:
    """その言語の文法の目次（なければ None）。

    localized: 表示言語の訳を重ねる（画面用）。False なら元のファイルのまま（解析の指示文用）。
    """
    p = GRAMMAR_DIR / f"{lang_key}.yaml"
    if not p.is_file():
        return None
    overlays = tuple(sorted((str(o), o.stat().st_mtime) for o in GRAMMAR_DIR.glob(f"*/{lang_key}.yaml")))
    base = _load(str(p), p.stat().st_mtime, overlays)
    if base is None or not localized:
        return base
    o = GRAMMAR_DIR / i18n.language() / f"{lang_key}.yaml"
    return _localize(base, str(o), o.stat().st_mtime) if o.is_file() else base


# ---------------------------------------------------------------------------
# 変化表と、出会った語形の照合
# ---------------------------------------------------------------------------
def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").casefold()
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if not unicodedata.combining(ch)).strip()


def features(grammar: str, lemma: str = "", tags: str = "") -> frozenset[str]:
    """「品詞・文法役割」のセル（例: 名詞・女性・複数・主格）を語の集合にする。辞書形と、
    解析で付いた文法特徴（tags。母語によらず目次の語で書かれる）も加える。"""
    text = f"{grammar or ''}・{tags or ''}"
    parts = {_fold(p) for p in re.split(r"[・,、/／\s（）()]+", text) if p.strip()}
    if lemma:
        parts.add(_fold(lemma))
    return frozenset(parts)


def _terms(label: str) -> list[set[str]]:
    """ラベル「1人称|ego 単数」→ [{1人称, ego}, {単数}]（「男性/女性」はどちらか）。"""
    return [{_fold(a) for a in re.split(r"[|/]", t) if a} for t in label.split()]


def label_text(label: str, terms: dict[str, str] | None = None) -> str:
    """表示用のラベル（| の後ろの照合用の別名を除き、表示言語の名前にする）。"""
    terms = terms or {}
    return " ".join("/".join(terms.get(a, a) for a in t.split("|")[0].split("/")) for t in label.split())


def matches(label: str, feats: frozenset[str]) -> bool:
    terms = _terms(label)
    return bool(terms) and all(t & feats for t in terms)


def cell_forms(item: Item, table: Table, forms: list[dict]) -> dict[tuple[int, int], list[str]]:
    """変化表のセル (行, 列) → そこに当てはまる、出会った語形。

    forms: {"surface", "lemma", "grammar", "paradigm"} のリスト。
    変化の型（paradigm）の見出しではその型の語だけを、それ以外（受動態・接続法など）ではすべての語を照合する。
    """
    out: dict[tuple[int, int], list[str]] = {}
    for f in forms:
        if item.paradigm and f.get("paradigm") != item.id:
            continue
        feats = features(f.get("grammar", ""), f.get("lemma", ""), f.get("features", ""))
        if not all(matches(w, feats) for w in table.where):
            continue
        for r, (rl, _) in enumerate(table.rows):
            if not matches(rl, feats):
                continue
            for c, cl in enumerate(table.cols):
                if matches(cl, feats):
                    lst = out.setdefault((r, c), [])
                    if f["surface"] not in lst:
                        lst.append(f["surface"])
    return out


def _cell_html(v: str) -> str:
    """「ros|a」→ ros<b>a</b>（語尾を強調）。"""
    out = []
    for w in v.split(" "):
        if "|" in w:
            a, b = w.split("|", 1)
            out.append(f"{html.escape(a)}<b>{html.escape(b)}</b>")
        else:
            out.append(html.escape(w))
    return " ".join(out)


def table_html(table: Table, hits: dict[tuple[int, int], list[str]] | None = None,
               terms: dict[str, str] | None = None) -> str:
    """変化表の HTML。出会った語形があるセルは反転し、その語形を添える。"""
    hits = hits or {}
    head = "".join(f"<th>{html.escape(label_text(c, terms))}</th>" for c in table.cols)
    body = []
    for r, (rl, cells) in enumerate(table.rows):
        tds = []
        for c, v in enumerate(cells):
            met = hits.get((r, c))
            if met:
                tds.append(f'<td class="met">{_cell_html(v)}<span>{html.escape(" · ".join(met[:4]))}'
                           f'{" …" if len(met) > 4 else ""}</span></td>')
            else:
                tds.append(f"<td>{_cell_html(v)}</td>")
        body.append(f"<tr><th>{html.escape(label_text(rl, terms))}</th>{''.join(tds)}</tr>")
    cap = f"<caption>{html.escape(table.caption)}</caption>" if table.caption else ""
    return f'<table class="pd">{cap}<thead><tr><th></th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'

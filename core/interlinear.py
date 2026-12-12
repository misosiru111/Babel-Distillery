"""行間訳ビュー（原文と訳を上下に並べ、構造を色・線・括弧で示す）の HTML 生成。

JavaScript は使わず、CSS の :hover / :has() だけで次を実現する。
- 語にカーソル → 解説ポップアップ ＋ 対応する訳の部分をハイライト
- 訳の部分にカーソル → 対応する原文の語をハイライト
- 句・節の括弧や凡例にカーソル → まとまり／同じ役割の語をハイライト
表示レイヤー（色分け・語幹語尾・句・逐語訳・訳す順）はルート要素のクラスで切り替える。
"""

from __future__ import annotations

import html
import re
import unicodedata

from core import i18n
from core.config_loader import LanguageConfig
from core.llm_analyzer import AnalysisResult, Segment, Sentence, SubLine

# 役割ごとの既定色（白地で読みやすい、彩度を抑えた色）
ROLE_COLORS = {
    "subject": "#2F5D8A",
    "verb": "#B0432B",
    "object": "#3B7A57",
    "complement": "#7B5EA7",
    "modifier": "#A27B2C",
    "adverbial": "#2D7D7E",
    "connector": "#8C8C8C",
    "other": "#B5B5B5",
}
_FALLBACK = ["#2F5D8A", "#B0432B", "#3B7A57", "#7B5EA7", "#A27B2C", "#2D7D7E", "#8C8C8C"]
NEUTRAL = "#B5B5B5"

LAYERS = ("color", "morph", "group", "subs", "new", "gloss", "order")


def layer_label(key: str) -> str:
    return i18n.t(f"layer.{key}")
DEFAULT_LAYERS = ["color", "morph", "group", "subs", "new"]
MAX_GROUP_LEVELS = 3

esc = html.escape


def role_colors(lang: LanguageConfig) -> dict[str, str]:
    return {
        r.key: r.color or ROLE_COLORS.get(r.key) or _FALLBACK[i % len(_FALLBACK)]
        for i, r in enumerate(lang.sentence_roles)
    }


# ---------------------------------------------------------------------------
# 文字列ユーティリティ
# ---------------------------------------------------------------------------
def _fold(s: str) -> str:
    """1 文字ずつ「長音記号などを外して小文字化」する（長さを保つ）。"""
    out = []
    for ch in s:
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        out.append(base[:1].lower() if base else "\0")
    return "".join(out)


def _locate(source: str, surfaces: list[str]) -> list[tuple[int, int] | None]:
    """各語が原文のどこにあるかを先頭から順に探す（見つからなければ None）。"""
    folded = _fold(source)
    spans: list[tuple[int, int] | None] = []
    cursor = 0
    for surf in surfaces:
        f = _fold(unicodedata.normalize("NFC", (surf or "").strip()))
        if not f:
            spans.append(None)
            continue
        idx = folded.find(f, cursor)
        first = idx
        # 単語の途中に一致した場合は次の候補を探す
        while idx != -1:
            before = folded[idx - 1] if idx > 0 else " "
            after = folded[idx + len(f)] if idx + len(f) < len(folded) else " "
            if not before.isalnum() and not after.isalnum():
                break
            idx = folded.find(f, idx + 1)
        idx = idx if idx != -1 else first
        if idx == -1:
            spans.append(None)
            continue
        spans.append((idx, idx + len(f)))
        cursor = idx + len(f)
    return spans


def _split_morph(surface: str, stem: str, ending: str) -> tuple[str, str]:
    """表示用の語形を語幹と語尾に分ける。分けられなければ (語形, "")。"""
    if not ending:
        return surface, ""
    fs, fe, fw = _fold(stem), _fold(ending), _fold(surface)
    if fw == fs + fe and fs:
        k = len(fs)
    elif fe and fw.endswith(fe) and len(fe) < len(fw):
        k = len(fw) - len(fe)
    else:
        return surface, ""
    return surface[:k], surface[k:]


def _short_gloss(meaning: str) -> str:
    g = re.split(r"[、,，;；/（(]", meaning or "", maxsplit=1)[0].strip()
    return g if len(g) <= 12 else g[:11] + "…"


def sentence_texts(result: AnalysisResult, lang: LanguageConfig, source_text: str) -> list[str]:
    """原文を、行間訳ビューの文（行）ごとに切り分けた文字列（読み上げ用）。"""
    tokens = result.tokens
    source = unicodedata.normalize("NFC", source_text or "")
    if not tokens or not result.sentences:
        return [source.strip()] if source.strip() else []
    keys = [c.key for c in lang.table_columns]
    surface_key = "surface" if "surface" in keys else keys[0]
    spans = _locate(source, [t.cells.get(surface_key, "") for t in tokens])
    starts = []
    for s in result.sentences:
        located = [spans[p][0] for p in range(s.first_token, min(s.last_token, len(spans) - 1) + 1) if spans[p]]
        starts.append(min(located) if located else None)
    out = []
    for si in range(len(result.sentences)):
        a = 0 if si == 0 else starts[si]
        b = next((x for x in starts[si + 1:] if x is not None), len(source))
        if a is None:  # 原文の中に見つからない文は、語をつないで読む
            s = result.sentences[si]
            out.append(" ".join(tokens[p].cells.get(surface_key, "") for p in range(s.first_token, s.last_token + 1)
                                if p < len(tokens)))
        else:
            out.append(" ".join(source[a:b].split()))
    return out


# ---------------------------------------------------------------------------
# 描画
# ---------------------------------------------------------------------------
def render(
    result: AnalysisResult,
    lang: LanguageConfig,
    source_text: str,
    layers: list[str] | None = None,
    uid: str = "x",
    cells_override: list[dict[str, str]] | None = None,
    primary_code: str = "ja",
    sub_codes: dict[str, str] | None = None,
    new_flags: list[bool] | None = None,
    speak_button=None,
) -> str:
    """行間訳ビューの HTML（<style> 込み）を返す。

    sub_codes: 副訳の言語キー → 表示コード（例: english → en）。この順で副訳の行を並べる。
    new_flags: 語ごとの新出フラグ（● 印を付ける）。
    speak_button: 文の番号（0 から）→ 読み上げボタンの HTML。指定すると各文の番号の下に置く。
    """
    layers = DEFAULT_LAYERS if layers is None else layers
    tokens = result.tokens
    n = len(tokens)
    colors = role_colors(lang)
    role_label = {r.key: i18n.label("role", r.key, r.label) for r in lang.sentence_roles}
    root_cls = f"ip ip-{uid} " + " ".join(f"L-{k}" for k in layers)
    if n == 0:
        return f'<div class="{root_cls}"><div class="ja-only">{esc(result.translation)}</div></div>{_css(uid, set())}'

    cells = [t.cells for t in tokens]
    if cells_override is not None and len(cells_override) == n:
        cells = cells_override  # 分解テーブルで編集した内容を解説に反映
    is_new = list(new_flags) if new_flags is not None and len(new_flags) == n else [False] * n

    cols = lang.table_columns
    keys = [c.key for c in cols]
    surface_key = "surface" if "surface" in keys else keys[0]
    lemma_key = next((c.key for c in cols if c.format == "italic" and c.key != surface_key), None)
    grammar_key = "grammar" if "grammar" in keys else None
    meaning_key = lang.root_link_column or ("meaning" if "meaning" in keys else None)
    extra_cols = [c for c in cols if c.key not in {surface_key, lemma_key, grammar_key, meaning_key}]

    source = unicodedata.normalize("NFC", source_text or "")
    spans = _locate(source, [c.get(surface_key, "") for c in cells])

    everything = list(range(n))
    sentences: list[Sentence] = result.sentences or [
        Sentence(first_token=0, last_token=n - 1,
                 segments=[Segment(text=result.translation, tokens=everything, role="")],
                 subs=[SubLine(language=t.language, segments=[Segment(text=t.text, tokens=everything)])
                       for t in result.sub_translations])
    ]
    sub_codes = sub_codes or {}
    sub_order = list(sub_codes) + sorted(
        {sl.language for s in sentences for sl in s.subs} - set(sub_codes))
    has_subs = any(s.subs for s in sentences)

    # 文ごとの訳の行（主訳 → 副訳の順）と、各一片の通し番号
    lines_of: list[list[tuple[str | None, list[tuple[int, Segment]]]]] = []
    seg_of_token: dict[int, list[int]] = {}
    counter = 0
    for s in sentences:
        rows_s: list[tuple[str | None, list[Segment]]] = [(None, s.segments)]
        by_lang = {sl.language: sl for sl in s.subs}
        rows_s += [(lg, by_lang[lg].segments) for lg in sub_order if lg in by_lang]
        numbered = []
        for lg, segs in rows_s:
            items = []
            for seg in segs:
                items.append((counter, seg))
                for p in seg.tokens:
                    seg_of_token.setdefault(p, []).append(counter)
                counter += 1
            numbered.append((lg, items))
        lines_of.append(numbered)

    # 語 → 所属する句
    groups_of_token: dict[int, list[int]] = {}
    for gi, g in enumerate(result.groups):
        for p in range(g.first_token, g.last_token + 1):
            groups_of_token.setdefault(p, []).append(gi)

    # 文ごとの文字範囲（次の文の最初の語の直前まで）
    starts = []
    for s in sentences:
        located = [spans[p][0] for p in range(s.first_token, s.last_token + 1) if spans[p]]
        starts.append(min(located) if located else None)

    hover_keys: set[str] = set()
    rows: list[str] = []
    for si, s in enumerate(sentences):
        a, b = s.first_token, s.last_token
        sent_start = 0 if si == 0 else (starts[si] if starts[si] is not None else None)
        sent_end = next((x for x in starts[si + 1:] if x is not None), len(source))

        # --- 句の段（入れ子は内側ほど語の近く）
        levels: list[list[tuple[int, int, int]]] = []
        for gi, g in sorted(
            ((gi, g) for gi, g in enumerate(result.groups) if g.first_token <= b and g.last_token >= a),
            key=lambda x: (x[1].last_token - x[1].first_token, x[1].first_token),
        ):
            ga, gb = max(g.first_token, a), min(g.last_token, b)
            for lv in levels:
                if all(gb < x or ga > y for x, y, _ in lv):
                    lv.append((ga, gb, gi))
                    break
            else:
                if len(levels) < MAX_GROUP_LEVELS:
                    levels.append([(ga, gb, gi)])

        def piece(p: int) -> list[tuple[int, str] | None]:
            out: list[tuple[int, str] | None] = []
            for lv in levels:
                hit = next(((x, y, gi) for x, y, gi in lv if x <= p <= y), None)
                if hit is None:
                    out.append(None)
                    continue
                x, y, gi = hit
                kind = "se" if x == y == p else "s" if p == x else "e" if p == y else "m"
                out.append((gi, kind))
            return out

        # --- 訳す順（訳文の語順で最初に出てくる順）
        order: dict[int, int] = {}
        for seg in s.segments:
            for p in seg.tokens:
                if a <= p <= b and p not in order:
                    order[p] = len(order) + 1

        # --- 原文の行
        parts: list[str] = []
        prev_end = sent_start
        last_token_in_sentence = None
        for p in range(a, b + 1):
            span = spans[p]
            if span and prev_end is not None and span[0] >= prev_end:
                parts.append(_between(source[prev_end:span[0]], piece_prev=last_token_in_sentence,
                                      piece_next=p, piece=piece, levels=len(levels)))
            surface = source[span[0]:span[1]] if span else cells[p].get(surface_key, "")
            parts.append(_token_html(
                p, surface, tokens[p], cells[p], colors, role_label, order.get(p), piece(p), result,
                seg_of_token.get(p, []), groups_of_token.get(p, []),
                lemma_key, grammar_key, meaning_key, extra_cols, is_new[p],
            ))
            hover_keys.add(f"t{p}")
            if span:
                prev_end = span[1]
            last_token_in_sentence = p
        if prev_end is not None and prev_end < sent_end:
            parts.append(_between(source[prev_end:sent_end], piece_prev=None, piece_next=None,
                                  piece=piece, levels=len(levels), trailing=True))

        # --- 訳の行（主訳と副訳）
        tr_lines: list[str] = []
        for lg, items in lines_of[si]:
            spans_html: list[str] = []
            for j, seg in items:
                role = seg.role or (tokens[seg.tokens[0]].role if len(seg.tokens) == 1 else "")
                k = [f"s{j}", *(f"t{p}" for p in seg.tokens), *([f"r{role}"] if role else [])]
                k += sorted({f"g{gi}" for p in seg.tokens for gi in groups_of_token.get(p, [])})
                # 同じ語に対応する他の訳（主訳 ⇄ 副訳）の一片も一緒に光らせる
                k += sorted({f"s{x}" for p in seg.tokens for x in seg_of_token.get(p, []) if x != j})
                hover_keys.add(f"s{j}")
                spans_html.append(
                    f'<span class="sg" data-h="s{j}" data-k="{" ".join(k)}" '
                    f'style="--c:{colors.get(role, NEUTRAL)}">{esc(seg.text)}</span>'
                )
            code = primary_code if lg is None else sub_codes.get(lg, lg[:3])
            lc = f'<span class="lc">{esc(code.upper())}</span>' if has_subs else ""
            cls = "ja" if lg is None else "sub"
            tr_lines.append(f'<div class="{cls}">{lc}<span class="tx">{"".join(spans_html)}</span></div>')

        rows.append(
            f'<div class="row"><div class="no">{si + 1:02d}{speak_button(si) if speak_button else ""}</div>'
            f'<div class="body"><div class="src">{"".join(parts)}</div>'
            f'{"".join(tr_lines)}</div></div>'
        )

    # --- 凡例（本文に出てくる役割だけ）
    used = [r for r in lang.sentence_roles if any(t.role == r.key for t in tokens)]
    legend = "".join(
        f'<span class="lg" data-h="r{r.key}" style="--c:{colors[r.key]}" title="{esc(r.description)}">{esc(role_label[r.key])}</span>'
        for r in used
    )
    if any(is_new):
        legend += f'<span class="lg nwl" title="{esc(i18n.t("il.new_title"))}">{esc(i18n.t("il.new"))}</span>'
    hover_keys |= {f"r{r.key}" for r in used}
    hover_keys |= {f"g{gi}" for gi in range(len(result.groups))}

    head = (
        f'<div class="head"><div class="lgd">{legend}</div>'
        f'<div class="hint">{esc(i18n.t("il.hint"))}</div></div>'
    )
    return f'<div class="{root_cls}">{head}{"".join(rows)}</div>{_css(uid, hover_keys)}'


def _between(text: str, *, piece_prev, piece_next, piece, levels: int, trailing: bool = False) -> str:
    """語と語の間の文字（句読点・改行）を描く。空白は語の余白で表現する。"""
    out = []
    chunks = re.split(r"(\n)", text)
    for c in chunks:
        if c == "\n":
            if not trailing:
                out.append('<span class="nl"></span>')
            continue
        c = c.strip()
        if not c:
            continue
        # 前後の語が同じ句に属していれば括弧の線をつなげる
        rows = []
        if piece_prev is not None and piece_next is not None:
            pa, pb = piece(piece_prev), piece(piece_next)
            for x, y in zip(pa, pb):
                rows.append(
                    f'<span class="gr"><span class="gp m" data-h="g{x[0]}" data-gp="g{x[0]}"></span></span>'
                    if x and y and x[0] == y[0] else '<span class="gr"></span>'
                )
        else:
            rows = ['<span class="gr"></span>'] * levels
        out.append(
            f'<span class="pn"><span class="od"></span><span class="w">{esc(c)}</span>'
            f'<span class="bar0"></span><span class="gl"></span>{"".join(rows)}</span>'
        )
    return "".join(out)


def _token_html(
    p, surface, tok, cells, colors, role_label, order_no, pieces, result,
    seg_ids, group_ids, lemma_key, grammar_key, meaning_key, extra_cols, is_new=False,
) -> str:
    role = tok.role
    color = colors.get(role, NEUTRAL)
    stem, ending = _split_morph(surface, tok.stem, tok.ending)
    word = esc(stem) + (f'<span class="en">{esc(ending)}</span>' if ending else "")
    keys = [f"t{p}", *(f"s{j}" for j in seg_ids), *(f"g{g}" for g in group_ids), *([f"r{role}"] if role else [])]

    # 解説ポップアップ
    lines = []
    head = f'<i>{esc(cells.get(lemma_key, ""))}</i>' if lemma_key and cells.get(lemma_key) else f"<i>{esc(surface)}</i>"
    rl = f'<span class="trl" style="--c:{color}">{esc(role_label.get(role, ""))}</span>' if role else ""
    lines.append(f'<span class="t1">{head}{rl}</span>')
    if is_new:
        lines.append(f'<span class="t6">● {esc(i18n.t("il.new_word"))}</span>')
    if grammar_key and cells.get(grammar_key):
        lines.append(f'<span class="t2">{esc(cells[grammar_key])}</span>')
    if meaning_key and cells.get(meaning_key):
        lines.append(f'<span class="t3">{esc(cells[meaning_key])}</span>')
    if tok.ending_note:
        lines.append(f'<span class="t4">{esc(tok.ending_note)}</span>')
    if tok.roots:
        lines.append(f'<span class="t5"><em>{esc(i18n.t("il.roots"))}</em>{esc(" ・ ".join(tok.roots))}</span>')
    for c in extra_cols:
        if cells.get(c.key):
            lines.append(f'<span class="t5"><em>{esc(i18n.label("col", c.key, c.label))}</em>{esc(cells[c.key])}</span>')
    tip = f'<span class="tip">{"".join(lines)}</span>'

    gloss = _short_gloss(cells.get(meaning_key, "")) if meaning_key else ""
    od = f'<span class="od">{order_no or ""}</span>'

    grs = []
    for pc in pieces:
        if pc is None:
            grs.append('<span class="gr"></span>')
            continue
        gi, kind = pc
        g = result.groups[gi]
        inner = ""
        if kind in ("s", "se"):
            gtip = [f'<span class="t1"><b>{esc(g.label)}</b></span>']
            if g.note:
                gtip.append(f'<span class="t3">{esc(g.note)}</span>')
            if g.topic:
                gtip.append(f'<span class="t5"><em>{esc(i18n.t("il.grammar"))}</em>{esc(g.topic)}</span>')
            inner = f'<span class="lb">{esc(g.label)}</span><span class="tip">{"".join(gtip)}</span>'
        grs.append(f'<span class="gr"><span class="gp {kind}" data-h="g{gi}" data-gp="g{gi}">{inner}</span></span>')

    return (
        f'<span class="tk{" nw" if is_new else ""}" data-k="{" ".join(keys)}" style="--c:{color}">'
        f'<span class="hz" data-h="t{p}">{od}<span class="w">{word}</span>'
        f'<span class="bar"></span><span class="gl">{esc(gloss)}</span>{tip}</span>'
        f'{"".join(grs)}</span>'
    )


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------
_BASE_CSS = """
.ip { --ink:#111; --ink2:#3a3a3a; --mute:#8a8a8a; --line:#e4e4e4; --pad:.3em;
  font-family:'Inter','Noto Sans JP',sans-serif; color:var(--ink); margin:.2rem 0 .4rem; }
.ip .head { display:flex; justify-content:space-between; align-items:center; gap:1rem; flex-wrap:wrap;
  padding:0 0 .7rem; border-bottom:1px solid var(--line); }
.ip .lgd { display:flex; flex-wrap:wrap; gap:.25rem .9rem; }
.ip .lg { display:inline-flex; align-items:center; gap:.4em; font-size:12px; color:var(--ink2); cursor:default; }
.ip .lg::before { content:""; width:9px; height:3px; border-radius:1px; background:var(--c); }
.ip .hint { font-family:'JetBrains Mono',monospace; font-size:10.5px; letter-spacing:.04em; color:var(--mute); }
.ip .row { display:grid; grid-template-columns:2rem 1fr; padding:1.3rem 0 1.1rem; border-bottom:1px solid var(--line); }
.ip .no { font-family:'JetBrains Mono',monospace; font-size:11px; color:var(--mute); padding-top:1.35rem; }
.ip .src { display:flex; flex-wrap:wrap; align-items:flex-start; row-gap:.9rem; margin-left:calc(-1 * var(--pad)); }
.ip .nl { flex-basis:100%; height:0; }
.ip .tk, .ip .pn { display:inline-flex; flex-direction:column; align-items:stretch; }
.ip .tk { padding:0 var(--pad); }
.ip .pn { margin-left:calc(-1 * var(--pad)); padding-right:var(--pad); }
.ip .hz { position:relative; display:flex; flex-direction:column; align-items:flex-start;
  border-radius:3px; padding:0 .12em; margin:0 -.12em; transition:opacity .12s, background-color .12s; cursor:default; }
.ip .hz:hover { z-index:30; }
.ip .od { font-family:'JetBrains Mono',monospace; font-size:10px; line-height:14px; height:14px; color:var(--mute); }
.ip .w { font-size:1.7rem; line-height:1.25; font-weight:400; letter-spacing:.005em; white-space:nowrap; }
.ip .en { color:var(--c); font-weight:600; }
.ip .bar { align-self:stretch; height:3px; border-radius:2px; background:var(--c); margin-top:.18rem; }
.ip .bar0 { height:3px; margin-top:.18rem; }
.ip .gl { font-size:11.5px; line-height:16px; min-height:16px; color:var(--mute); margin-top:.3rem; white-space:nowrap; }
.ip .gr { position:relative; height:24px; }
.ip .gp { position:absolute; top:3px; height:6px; border:0 solid #a8a8a8; border-bottom-width:1px; cursor:default; }
.ip .gp.m  { left:calc(-1 * var(--pad)); right:calc(-1 * var(--pad)); }
.ip .pn .gp.m { left:0; right:calc(-1 * var(--pad)); }
.ip .gp.s  { left:0; right:calc(-1 * var(--pad)); border-left-width:1px; }
.ip .gp.e  { left:calc(-1 * var(--pad)); right:0; border-right-width:1px; }
.ip .gp.se { left:0; right:0; border-left-width:1px; border-right-width:1px; }
.ip .gp .lb { position:absolute; top:8px; left:0; font-family:'JetBrains Mono',monospace; font-size:10px;
  letter-spacing:.03em; color:var(--mute); white-space:nowrap; }
.ip .ja, .ip .sub { display:flex; align-items:baseline; gap:.7rem; }
.ip .ja { margin-top:.35rem; font-size:1.02rem; line-height:2.1; color:var(--ink2); }
.ip .sub { margin-top:.05rem; font-size:.9rem; line-height:1.95; color:#5a5a5a; }
.ip .sub .sg { border-bottom-width:1px; }
.ip .lc { flex:none; width:1.6rem; font-family:'JetBrains Mono',monospace; font-size:9.5px; letter-spacing:.08em;
  color:var(--mute); }
.ip .tx { flex:1; min-width:0; }
.ip .sg { border-bottom:2px solid var(--c); padding:0 .06em; margin-right:.22em; border-radius:2px;
  transition:opacity .12s, background-color .12s; cursor:default; }
.ip .ja-only { font-size:1.05rem; line-height:2; padding:1rem 0; }

/* ツールチップ */
.ip .tip { display:none; position:absolute; bottom:calc(100% + 8px); left:0; z-index:40; width:max-content;
  min-width:150px; max-width:300px; padding:8px 11px 9px; background:#111; color:#f4f4f4; border-radius:3px;
  box-shadow:0 6px 24px rgba(0,0,0,.18); font-size:12px; line-height:1.6; white-space:normal; text-align:left;
  font-weight:400; letter-spacing:0; pointer-events:none; }
.ip .gp .tip { bottom:auto; top:26px; }
.ip .hz:hover > .tip, .ip .gp:hover > .tip { display:block; }
.ip .tip > span { display:block; }
.ip .tip .t1 { font-size:13px; display:flex; align-items:baseline; gap:.7em; }
.ip .tip .t1 i { font-family:'Inter',serif; font-size:14px; }
.ip .tip .trl { margin-left:auto; font-size:10.5px; color:#cfcfcf; display:inline-flex; align-items:center; gap:.35em; }
.ip .tip .trl::before { content:""; width:8px; height:8px; border-radius:50%; background:var(--c); }
.ip .tip .t2 { color:#cfcfcf; }
.ip .tip .t3 { color:#fff; }
.ip .tip .t4 { color:#cfcfcf; border-top:1px solid #333; margin-top:4px; padding-top:4px; }
.ip .tip .t5 { color:#bdbdbd; font-size:11.5px; }
.ip .tip .t6 { color:#f4f4f4; font-family:'JetBrains Mono',monospace; font-size:10px; letter-spacing:.06em; }

/* 新出語: 語の右肩に小さな黒丸 */
.ip .tk.nw > .hz > .w { position:relative; }
.ip.L-new .tk.nw > .hz > .w::after { content:""; position:absolute; top:.2em; right:-5px; width:4px; height:4px;
  border-radius:50%; background:var(--ink); }
.ip .lg.nwl::before { width:5px; height:5px; border-radius:50%; background:var(--ink); }
.ip:not(.L-new) .lg.nwl, .ip:not(.L-new) .tip .t6 { display:none; }
.ip .tip em { font-style:normal; font-family:'JetBrains Mono',monospace; font-size:10px; color:#8f8f8f;
  margin-right:.6em; letter-spacing:.04em; }

/* レイヤー切り替え */
.ip:not(.L-color) .bar { background:#cfcfcf; }
.ip:not(.L-color) .sg { border-bottom-color:#d6d6d6; }
.ip:not(.L-color) .en { color:inherit; }
.ip:not(.L-color) .lgd { visibility:hidden; }
.ip:not(.L-morph) .en { color:inherit; font-weight:inherit; }
.ip:not(.L-group) .gr { display:none; }
.ip:not(.L-gloss) .gl { display:none; }
.ip:not(.L-order) .od { display:none; }
.ip:not(.L-subs) .sub { display:none; }
.ip:not(.L-subs) .ja .lc { display:none; }
"""


def _css(uid: str, hover_keys: set[str]) -> str:
    root = f".ip-{uid}"
    active = f"{root}:has(.hz:hover, .sg:hover, .gp:hover, .lg:hover)"
    rules = [
        # 何かにカーソルが乗っている間は、関係のない語と訳を薄くする
        f"{active} .tk > .hz, {active} .sg, {active} .pn .w {{ opacity:.28; }}",
    ]
    for k in sorted(hover_keys):
        on = f'{root}:has([data-h="{k}"]:hover)'
        rules.append(
            f'{on} .tk[data-k~="{k}"] > .hz, {on} .sg[data-k~="{k}"] '
            "{ opacity:1; background-color:color-mix(in srgb, var(--c) 14%, transparent); }"
        )
        if k.startswith("g"):
            rules.append(f'{on} .gp[data-gp="{k}"] {{ border-color:#111; }}')
    return "<style>" + _BASE_CSS + "\n".join(rules) + "</style>"

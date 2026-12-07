"""単語: 辞書のように引ける一覧と、1 語の詳細（出会った語形・用例・語根・確認テストの成績・メモ）。"""

from __future__ import annotations

import html
from collections import Counter

import pandas as pd
import streamlit as st

from core.grammar_book import load_catalog
from core.i18n import t
from core.mastery import load_core_vocab, passed_directions
from core.quiz import DIRECTIONS, mistakes, tested_keys
from core.vocab import fold
from ui import context
from ui.style import empty, label

esc = html.escape
ctx = context.get()
lang, lk, store = ctx.lang, ctx.lang_key, ctx.store
_, quizzes = ctx.vocab()
labels = ctx.dir_labels()
SORTS = ("no", "abc", "core", "miss", "seen")

rows = store.word_rows(lk)
if not rows:
    empty("Aa", t("words.empty"))
    st.page_link("app_pages/read.py", label=t("nav.read"), icon=":material/auto_stories:")
    st.stop()

# --- 一覧に添える情報（テストの成績・誤答・コア語彙の順位・語根）
passed = passed_directions(quizzes)
tested = tested_keys(quizzes)
key_of = {w: k for q in quizzes for w, k in zip(q.words, q.word_keys)}
miss = Counter(key_of.get(m["word"], "") for m in mistakes(quizzes) if m["word"])
core = load_core_vocab(lang)
roots_of = store.word_roots(lk)
a, b = labels["to_primary"], labels["to_target"]


def test_state(key: str) -> str:
    p = passed.get(key, set())
    if len(p) == len(DIRECTIONS):
        return "○ ○"
    if p:
        return f"○ {a if 'to_primary' in p else b}"
    return "×" if key in tested else ""


# --- 検索と絞り込み
with st.container(horizontal=True, vertical_alignment="center"):
    q = st.text_input(t("words.search"), key=f"wq_{lk}", placeholder=t("words.search_ph"),
                      label_visibility="collapsed", icon=":material/search:", width=360)
    status = st.segmented_control(t("words.status"), ["learning", "known"], key=f"wst_{lk}",
                                  format_func=lambda s: t(f"words.{s}"), label_visibility="collapsed")
    pos_all = sorted({r["pos"] for r in rows if r["pos"]})
    pos = st.multiselect(t("words.pos"), pos_all, key=f"wpos_{lk}", placeholder=t("words.pos_ph"),
                         label_visibility="collapsed", width=220)
    sort = st.selectbox(t("words.sort"), SORTS, key=f"wsort_{lk}", format_func=lambda s: t(f"words.sort_{s}"),
                        label_visibility="collapsed", icon=":material/sort:", width=200)

fq = fold(q, lang.answer_equivalents)
out = []
for r in rows:
    if status and r["status"] != status:
        continue
    if pos and r["pos"] not in pos:
        continue
    roots = roots_of.get(r["key"], []) or roots_of.get(r["lemma"], [])
    if fq:  # 見出し語・意味・品詞・出会った語形・語根（用例の文全体は探さない）
        hay = fold(" ".join([r["lemma"], r["meaning"], r["pos"], r["surfaces"] or "", " ".join(roots)]),
                   lang.answer_equivalents)
        if fq not in hay:
            continue
    rank = core.index.get(r["key"]) if core else None
    out.append({
        "key": r["key"], "no": r["no"], "lemma": r["lemma"], "pos": r["pos"], "meaning": r["meaning"],
        "status": t(f"words.{r['status']}"), "seen": r["seen"], "test": test_state(r["key"]),
        "miss": miss.get(r["key"], 0), "core": rank + 1 if rank is not None else None, "roots": " ".join(roots),
    })
key_fn = {
    "no": lambda x: x["no"], "abc": lambda x: fold(x["lemma"]),
    "core": lambda x: (x["core"] is None, x["core"] or 0), "miss": lambda x: (-x["miss"], x["no"]),
    "seen": lambda x: (-x["seen"], x["no"]),
}[sort or "no"]
out.sort(key=key_fn)
if not out:
    empty("—", t("words.no_match"))
    st.stop()

df = pd.DataFrame(out)
# 空欄が「None」と出ないよう、コア順位は文字で表示する（数の順に並べるには「コア語彙順」を使う）
df["core"] = df["core"].map(lambda v: "" if v is None or pd.isna(v) else str(int(v)))
cols = ["no", "lemma", "pos", "meaning", "status", "seen", "test", "miss"] + (["core"] if core else []) + ["roots"]
event = st.dataframe(
    df[cols], hide_index=True, width="stretch", height=min(38 + 35 * len(out), 460),
    on_select="rerun", selection_mode="single-row", key=f"wtab_{lk}_{sort}",
    alt=t("words.table_alt", n=len(out)),
    column_config={
        "no": st.column_config.NumberColumn("No", width=52),
        "lemma": st.column_config.TextColumn(t("words.c_lemma"), width="medium"),
        "pos": st.column_config.TextColumn(t("words.c_pos")),
        "meaning": st.column_config.TextColumn(t("words.c_meaning"), width="large"),
        "status": st.column_config.TextColumn(t("words.c_status")),
        "seen": st.column_config.NumberColumn(t("words.c_seen"), help=t("words.c_seen_help"), width=64),
        "test": st.column_config.TextColumn(t("words.c_test"), help=t("words.c_test_help", a=a, b=b)),
        "miss": st.column_config.NumberColumn(t("words.c_miss"), help=t("words.c_miss_help"), width=56),
        "core": st.column_config.TextColumn(t("words.c_core"), help=t("words.c_core_help"), width=78,
                                            alignment="right"),
        "roots": st.column_config.TextColumn(t("words.c_roots")),
    },
)
picked = event.selection.rows if event and event.selection else []
if not picked:
    st.stop()

# ---------------------------------------------------------------------------
# 1 語の詳細
# ---------------------------------------------------------------------------
key = out[picked[0]]["key"]
w = store.word_detail(lk, key)
if not w:
    st.stop()
catalog = load_catalog(lk)
items = catalog.items if catalog else {}
st.html(
    f'<div class="wd-h"><span class="lm">{esc(w["lemma"])}</span>'
    f'<span class="ps">{esc(w["pos"])}</span><span class="mn">{esc(w["meaning"])}</span>'
    f'<span class="no">No.{w["no"]} · {esc(w["added"])}</span></div>'
)
left, right = st.columns([1.5, 1], gap="large")
with left:
    if w["forms"]:
        label(t("words.forms"))
        st.html('<div class="wf">' + "".join(
            f'<div><b>{esc(f["surface"])}</b><span>{esc(f["grammar"])}</span>'
            f'<span class="pd">{esc(items[f["paradigm"]].title) if f["paradigm"] in items else ""}</span>'
            f'<span class="n">×{f["n"]}</span></div>'
            for f in w["forms"]) + "</div>")
    label(t("words.examples", n=len(w["occurrences"])))
    if w["occurrences"]:
        st.html('<div class="wx">' + "".join(
            f'<div><div class="s">{esc(o["sentence"] or o["surface"])}</div>'
            + (f'<div class="t">{esc(o["translation"])}</div>' if o["translation"] else "")
            + f'<div class="m"><b>{esc(o["surface"])}</b>'
            + (f' · {esc(o["grammar"])}' if o["grammar"] else "")
            + (f' · {esc(o["meaning"])}' if o["meaning"] else "")
            + f' · {esc(o["title"])} · {esc(o["added"])}</div></div>'
            for o in w["occurrences"]) + "</div>")
with right:
    label(t("words.status"))
    new_status = st.segmented_control(
        t("words.status"), ["learning", "known"], default=w["status"], key=f"wd_st_{lk}_{key}",
        label_visibility="collapsed", format_func=lambda s: t(f"words.{s}"),
    )
    if new_status and new_status != w["status"]:
        store.update_word(lk, key, status=new_status)
        ctx.refresh()
        st.rerun()
    hist = []
    for qz in quizzes:
        if key not in qz.word_keys:
            continue
        for att in qz.attempts:
            part = qz.part(att.direction)
            it = next((x for x in part.items if x.kind == "word" and x.word in qz.words
                       and qz.word_keys[qz.words.index(x.word)] == key), None) if part else None
            if it is None:
                continue
            bid = f"{it.id}.1"
            ok = att.marks.get(bid) == "ok" or bid in att.judged
            hist.append(f'<span class="{"ok" if ok else "ng"}">{"○" if ok else "×"} '
                        f'{esc(labels.get(att.direction, att.direction))} {esc(att.at[5:10].replace("-", "/"))}</span>')
    if hist:
        label(t("words.tests"))
        st.html(f'<div class="wt">{"".join(hist)}</div>')
    if w["roots"]:
        label(t("words.roots"))
        st.html("".join(
            f'<div class="wr"><b>{esc(r["root"])}</b>'
            + (f' <span>{esc(r["meaning"])}</span>' if r["meaning"] else "")
            + (f'<div class="c">{esc(" / ".join(r["cognates"]))}</div>' if r["cognates"] else "")
            + (f'<div class="f">{esc(t("words.family"))} {esc(", ".join(r["family"]))}</div>' if r["family"] else "")
            + "</div>"
            for r in w["roots"]))
    label(t("words.memo"))
    memo = st.text_area(t("words.memo"), value=w["memo"], key=f"wd_memo_{lk}_{key}", height=120,
                        label_visibility="collapsed", placeholder=t("words.memo_ph"))
    if st.button(t("common.save"), key=f"wd_memo_save_{lk}_{key}", disabled=memo == w["memo"], icon=":material/save:"):
        store.update_word(lk, key, memo=memo)
        st.rerun()

"""文法: 固定の目次から、見出しごとに引ける自分の文法書。

見出しごとに 概要・変化表（出会った語形を反転表示）・この型の語・用例（原文と出典）・自分のメモ を並べる。
解析で目次に振り分けられなかった用例は「未分類」に入り、ここで見出しへ振り分け直せる。
目次のない言語は、解析で付いた名前（構文パターン）ごとにまとめる。
"""

from __future__ import annotations

import html
from collections import defaultdict

import pandas as pd
import streamlit as st

from core.grammar_book import UNSORTED, Catalog, Item, cell_forms, load_catalog, table_html
from core.i18n import t
from core.vocab import fold
from ui import context
from ui.style import empty, label

esc = html.escape
ctx = context.get()

# 目次の見出し一覧のスクロール位置を、見出しを選んだあと（再実行）も保つ。
# 再実行の途中で一覧の中身が一瞬消えてスクロールが先頭に戻されるので、ユーザーが動かした位置を覚えて戻す。
# 位置は検索語ごとに覚える（検索を変えたら先頭から）。
_KEEP_TOC_SCROLL = """<script>
(() => {
  if (window.__gtocKeep) return;
  window.__gtocKeep = true;
  const saved = {};
  let changed = 0;
  const query = () => (document.querySelector('.st-key-gtoc input') || {}).value || '';
  new MutationObserver(() => {
    changed = performance.now();
    const e = document.querySelector('.st-key-gtoc_list');
    if (!e) return;
    if (!e.__gtoc) {
      e.__gtoc = true;
      e.addEventListener('scroll', () => {
        if (performance.now() - changed > 400) saved[query()] = e.scrollTop;  // 書き換え中のスクロールは覚えない
      }, { passive: true });
    }
    const want = saved[query()] || 0;
    if (Math.abs(e.scrollTop - want) > 1 && e.scrollHeight - e.clientHeight >= want) e.scrollTop = want;
  }).observe(document.body, { childList: true, subtree: true });
})();
</script>"""
ss = st.session_state
lk, store = ctx.lang_key, ctx.store


def _examples_html(examples: list[dict], show_topic: bool = True) -> str:
    return '<div class="gx">' + "".join(
        f'<div><div class="e">{esc(e["example"]) or "—"}</div>'
        + (f'<div class="x">{esc(e["explanation"])}</div>' if e["explanation"] else "")
        + '<div class="m">' + (f'{esc(e["topic"])} · ' if show_topic else "")
        + f'{esc(e["title"]) or "—"} · {esc(e["added"])}</div></div>'
        for e in examples) + "</div>"


def _memo(key: str) -> None:
    label(t("words.memo"))
    cur = store.grammar_memo(lk, key)
    memo = st.text_area(t("words.memo"), value=cur, key=f"gmemo_{lk}_{key}", height=140, label_visibility="collapsed",
                        placeholder=t("grammar.memo_ph"))
    if st.button(t("common.save"), key=f"gmemo_save_{lk}_{key}", disabled=memo == cur, icon=":material/save:"):
        store.set_grammar_memo(lk, key, memo)
        st.rerun()


def _reassign(catalog: Catalog, examples: list[dict], key: str) -> None:
    """用例の見出しを振り分け直す表。"""
    items = catalog.items
    df = pd.DataFrame([{"id": e["id"], "example": e["example"], "topic": e["topic"], "item": e["item"] or "_"}
                       for e in examples])
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key=f"gre_{lk}_{key}", disabled=["id", "example", "topic"],
        alt=t("grammar.alt_reassign", n=len(examples)),
        column_order=["example", "topic", "item"],
        column_config={
            "example": st.column_config.TextColumn(t("read.example")),
            "topic": st.column_config.TextColumn(t("read.topic")),
            "item": st.column_config.SelectboxColumn(
                t("read.item"), options=["_"] + list(items), required=True,
                format_func=lambda k: f"{items[k].chapter} › {items[k].title}" if k in items else t("grammar.unsorted")),
        },
    )
    changed = [(int(r["id"]), (r["item"] or "_").strip("_")) for r, (_, o) in zip(edited.to_dict("records"), df.iterrows())
               if (r["item"] or "_") != o["item"]]
    if st.button(t("grammar.reassign_save", n=len(changed)), key=f"gre_save_{lk}_{key}", disabled=not changed,
                 icon=":material/save:"):
        for ex_id, item in changed:
            store.set_example_item(ex_id, item)
        st.rerun()


examples = store.grammar_examples(lk)
forms = store.forms(lk)
catalog = load_catalog(lk)

# --- 目次のない言語: 解析で付いた名前ごと
if catalog is None:
    if not examples:
        empty("§", t("grammar.empty"))
        st.stop()
    by_topic: dict[str, list[dict]] = defaultdict(list)
    for e in examples:
        by_topic[e["topic"]].append(e)
    topic = st.selectbox(t("read.topic"), sorted(by_topic), key=f"gt_{lk}", help=t("grammar.no_catalog"),
                         format_func=lambda x: f"{x}（{len(by_topic[x])}）")
    st.html(_examples_html(by_topic[topic], show_topic=False))
    _memo(f"topic:{topic}")
    st.stop()

items = catalog.items
terms = catalog.term_map
by_item: dict[str, list[dict]] = defaultdict(list)
for e in examples:
    by_item[e["item"] if e["item"] in items else UNSORTED].append(e)
hits = {it.id: [cell_forms(it, tb, forms) for tb in it.tables] for it in items.values()}
met = {k: len({s for h in v for lst in h.values() for s in lst}) for k, v in hits.items()}

sel_key = f"gsel_{lk}"
# 左の目次は本文をスクロールしても画面に残り、見出しの一覧だけを別にスクロールできる
# （ui/style.py の .st-key-gtoc / .st-key-gtoc_list）
row = st.container(horizontal=True, gap="large", key="grow")
left = row.container(key="gtoc", width=300)
right = row.container(key="gbody")
with left:
    q = st.text_input(t("grammar.search"), key=f"gq_{lk}", placeholder=t("grammar.search_ph"),
                      label_visibility="collapsed", icon=":material/search:")
    fq = fold(q)
    toc = st.container(key="gtoc_list")

    def hit(it: Item) -> bool:
        if not fq:
            return True
        text = " ".join([it.title, it.about, *it.aliases,
                         *(f'{e["example"]} {e["topic"]} {e["explanation"]}' for e in by_item.get(it.id, []))])
        return fq in fold(text)

    sel = ss.get(sel_key) or next((i for i in items if by_item.get(i) or met.get(i)), next(iter(items)))
    for ch, its in catalog.chapters:
        shown = [it for it in its if hit(it)]
        if not shown:
            continue
        toc.html(f'<div class="gch">{esc(ch)}</div>')
        for it in shown:
            n_ex, n_f = len(by_item.get(it.id, [])), met.get(it.id, 0)
            badge = " · ".join(x for x in [f"{t('grammar.n_ex')} {n_ex}" if n_ex else "",
                                           f"{t('grammar.n_forms')} {n_f}" if n_f else ""] if x)
            toc.button(f"{'▸ ' if it.id == sel else ''}{it.title}" + (f"　{badge}" if badge else ""),
                      key=f"gi_{lk}_{it.id}", type="tertiary", on_click=ss.__setitem__, args=(sel_key, it.id))
    if by_item.get(UNSORTED):
        toc.html(f'<div class="gch">{esc(t("grammar.unsorted"))}</div>')
        toc.button(f"{'▸ ' if sel == UNSORTED else ''}{t('grammar.unsorted_items')}　{len(by_item[UNSORTED])}",
                  key=f"gi_{lk}__unsorted", type="tertiary", on_click=ss.__setitem__, args=(sel_key, UNSORTED),
                  help=t("grammar.unsorted_help"))
    st.html(_KEEP_TOC_SCROLL, unsafe_allow_javascript=True)

with right:
    if sel == UNSORTED:
        st.html(f'<div class="gh"><span class="c">{esc(t("grammar.unsorted"))}</span>'
                f'<span class="t">{esc(t("grammar.unsorted_items"))}</span></div>')
        _reassign(catalog, by_item[UNSORTED], "unsorted")
        topics = sorted({e["topic"] for e in by_item[UNSORTED]})
        memos = [(x, store.grammar_memo(lk, f"topic:{x}")) for x in topics]
        memos = [(x, m) for x, m in memos if m]
        if memos:
            label(t("grammar.old_memos"))
            for x, m in memos:
                with st.expander(x):
                    st.markdown(m)
        st.stop()
    it = items.get(sel) or next(iter(items.values()))
    st.html(f'<div class="gh"><span class="c">{esc(it.chapter)}</span><span class="t">{esc(it.title)}</span></div>'
            + (f'<div class="ga">{esc(it.about)}</div>' if it.about else ""))
    for tb, h in zip(it.tables, hits[it.id]):
        st.html(table_html(tb, h, terms))
    if it.paradigm:
        words: dict[str, list[str]] = defaultdict(list)
        for f in forms:
            if f["paradigm"] == it.id and f["surface"] not in words[f["lemma"]]:
                words[f["lemma"]].append(f["surface"])
        if words:
            label(t("grammar.words_of_type", n=len(words)))
            st.html('<div class="gw">' + "".join(
                f'<span><b>{esc(lm)}</b> {esc(", ".join(s[:6]))}</span>' for lm, s in sorted(words.items()))
                + "</div>")
    exs = by_item.get(it.id, [])
    label(t("words.examples", n=len(exs)))
    if exs:
        st.html(_examples_html(exs))
        with st.expander(t("grammar.reassign"), icon=":material/swap_horiz:"):
            _reassign(catalog, exs, it.id)
    _memo(it.id)

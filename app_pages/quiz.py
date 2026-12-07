"""確認テスト: 新出単語がたまるごとに作られる記述式のテストと、誤答集。"""

from __future__ import annotations

import html
import re

import streamlit as st

from core.i18n import t
from core.llm_analyzer import LLMError
from core.mastery import passed_directions
from core.quiz import (
    DIRECTIONS,
    Attempt,
    Item,
    Quiz,
    ai_judge,
    blank_id,
    create_due_quizzes,
    cue_spans,
    grade,
    mark,
    mistakes,
    now_iso,
    remake_quiz,
    score,
    shown_alternatives,
    tested_keys,
)
from core.store import StoreError
from core.vocab import untested
from ui import context
from ui.style import empty, label

esc = html.escape
ctx = context.get()
ss = st.session_state
lang, lk, store, settings = ctx.lang, ctx.lang_key, ctx.store, ctx.settings
index, quizzes = ctx.vocab()
labels = ctx.dir_labels()
pending = untested(index, tested_keys(quizzes))
size = settings.quiz_batch_size
MARK = {"ok": "○", "near": "△", "ng": "×"}


def qname(q: Quiz) -> str:
    return t("quiz.name", n=f"{q.number:03d}")


def _template_html(template: str, only: int | None = None) -> str:
    """訳文の枠。空欄は下線と、その上の番号（only を指定するとその空欄だけ番号を付ける）。"""
    def blank(m: re.Match) -> str:
        n = int(m.group(1))
        return f'<span class="bk"><i>{n if only in (None, n) else ""}</i></span>'
    return re.sub(r"\{(\d+)\}", blank, esc(template))


def _spans(it: Item) -> list[tuple[int, int, int]] | None:
    """出題する文の中で、空欄に当たる部分の位置 (始め, 終わり, 番号)。手がかりのない以前のテストは None。"""
    found = cue_spans(it.prompt, [b.cue for b in it.blanks])
    return sorted((a, b, n) for n, (a, b) in enumerate(found, 1)) if found else None


def _source_html(it: Item, only: int | None = None) -> str:
    """出題する文。空欄に当たる部分に下線を引き、その上に番号を付ける。"""
    spans = _spans(it)
    if not spans:
        return esc(it.prompt)
    out, pos = [], 0
    for a, b, n in spans:
        if only is not None and n != only:
            continue
        out.append(esc(it.prompt[pos:a]) + f'<span class="cz"><i>{n}</i>{esc(it.prompt[a:b])}</span>')
        pos = b
    return "".join(out) + esc(it.prompt[pos:])


def _sentence_html(it: Item, show_hint: bool, only: int | None = None) -> str:
    """文の問題: 出題する文と、ヒント（訳文の枠・語の意味）。手がかりのない以前のテストは、いつも訳文の枠を見せる。"""
    cued = _spans(it) is not None
    out = f'<div class="src">{_source_html(it, only)}</div>'
    if show_hint or not cued:
        out += f'<div class="tpl">{_template_html(it.template, only)}</div>'
    if show_hint and it.gloss:
        out += f'<div class="gl">{esc(it.gloss)}</div>'
    return out


def _answer_line(it: Item, n: int) -> str:
    b = it.blanks[n - 1]
    alts = shown_alternatives(b)
    alt = f'<span class="alt"> / {esc(" / ".join(alts))}</span>' if alts else ""
    return f'<span class="ans">{esc(b.answer)}</span>{alt}'


# ---------------------------------------------------------------------------
# 誤答集
# ---------------------------------------------------------------------------
def show_mistakes() -> None:
    ms = mistakes(quizzes)
    if not ms:
        empty("×", t("quiz.no_mistakes"))
        return
    # その語をその方向で、いずれかの受験で正解していれば「克服」
    passed = passed_directions(quizzes)
    key_of = {w: k for q in quizzes for w, k in zip(q.words, q.word_keys)}
    by_no = {q.id: q for q in quizzes}
    for m in ms:
        m["solved"] = m["direction"] in passed.get(key_of.get(m["word"], ""), set())
    with st.container(horizontal=True, vertical_alignment="center"):
        words = {m["word"] for m in ms if m["word"]}
        solved = len({m["word"] for m in ms if m["solved"]})
        st.html(f'<div class="meta">{esc(t("quiz.mistake_stats", n=len(ms), w=len(words), s=solved))}</div>',
                width="content")
        st.space("stretch")
        hide = st.toggle(t("quiz.hide_solved"), value=True, key=f"miss_hide_{lk}", help=t("quiz.hide_solved_help"))
    shown = [m for m in ms if not (hide and m["solved"])]
    if not shown:
        empty("○", t("quiz.all_solved"))
        return

    # 語ごとにまとめ、間違えた回数の多い順
    groups: dict[str, list[dict]] = {}
    for m in shown:
        groups.setdefault(m["word"] or "—", []).append(m)
    order = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[1][0]["at"]))
    rows = []
    for word, lst in order:
        dirs = " · ".join(dict.fromkeys(labels.get(m["direction"], m["label"]) for m in lst))
        items = "".join(
            f'<div class="mz-i"><span class="q">{_source_html(m["item"], m["blank"]) if m["kind"] == "sentence" else esc(m["prompt"])}'
            + (f'<span class="ctx">{_template_html(m["item"].template, m["blank"])}</span>' if m["kind"] == "sentence" else "")
            + f'</span><span class="a">{esc(m["answer"]) if m["answer"] else "—"}</span>'
            f'<span class="c">{esc(m["correct"])}</span>'
            f'<span class="w">{esc(labels.get(m["direction"], m["label"]))} · '
            f'{esc(qname(by_no[m["quiz"]]) if m["quiz"] in by_no else m["quiz"])} · '
            f'{esc(m["at"][5:10].replace("-", "/"))}</span></div>'
            for m in lst
        )
        rows.append(f'<div class="mz"><div class="mz-h"><b>{esc(word)}</b><span>×{len(lst)} · {esc(dirs)}</span></div>'
                    f'<div class="mz-k"><span>{esc(t("quiz.k_question"))}</span><span>{esc(t("quiz.k_answer"))}</span>'
                    f'<span>{esc(t("quiz.k_correct"))}</span><span></span></div>{items}</div>')
    st.html(f'<div class="mzs">{"".join(rows)}</div>')

    # 誤答だけで練習（記録はしない）
    uniq: dict[tuple, dict] = {}
    for m in shown:
        uniq.setdefault((m["quiz"], m["direction"], m["item"].id, m["blank"]), m)
    drill = list(uniq.values())[:20]
    kb = f"drill_{lk}"
    label(t("quiz.drill", n=len(drill)))
    res = ss.get(kb)
    with st.form(kb + "_form", enter_to_submit=False, border=False):
        for i, m in enumerate(drill):
            a, b, c = st.columns([1.5, 1, 1], vertical_alignment="top")
            qh = _sentence_html(m["item"], False, m["blank"]) if m["kind"] == "sentence" else esc(m["prompt"])
            a.html(f'<div class="qp"><span class="qn">{i + 1:02d}</span><div>{qh}</div></div>')
            b.text_input(t("quiz.answer"), key=f"{kb}_{i}", label_visibility="collapsed",
                         placeholder=labels.get(m["direction"], m["label"]))
            if res is not None and i in res:
                c.html(f'<div class="mk {res[i]}"><span class="sym">{MARK[res[i]]}</span>'
                       f'<span class="nt">{esc(m["correct"])}</span></div>')
        if st.form_submit_button(t("quiz.check"), type="primary", icon=":material/done_all:"):
            ss[kb] = {i: mark(str(ss.get(f"{kb}_{i}", "") or ""), m["item"].blanks[m["blank"] - 1],
                              lang.answer_equivalents) for i, m in enumerate(drill)}
            st.rerun()
    if res is not None:
        ok = sum(1 for v in res.values() if v == "ok")
        st.html(f'<div class="meta">{ok} / {len(res)}</div>')


n_miss = len(mistakes(quizzes))
with st.container(horizontal=True, vertical_alignment="center"):
    view = st.segmented_control(
        t("quiz.view"), ["take", "mistakes"], default="take", required=True, key=f"quiz_view_{lk}",
        format_func=lambda v: t("quiz.take") if v == "take" else t("quiz.mistakes", n=n_miss),
        label_visibility="collapsed",
    )
    st.space("stretch")
    fill = min(len(pending), size)
    st.html(f'<div class="meta" title="{esc(t("quiz.next_help"))}">{esc(t("quiz.next", n=fill, size=size))}</div>',
            width="content")
    if len(pending) >= size:
        make = st.button(t("quiz.make", n=size), type="primary", icon=":material/add:", key="make_quiz")
    else:
        make = False

if make:
    try:
        with st.spinner(t("quiz.making")):
            made = create_due_quizzes(store, settings, lang, primary=ctx.native.ja, labels=labels, s=ctx.llm(),
                                      limit=1, native_en=ctx.native.en)
        ctx.refresh()
        context.flash("success", t("quiz.made", n=len(made)) if made else t("quiz.nothing"))
    except (LLMError, StoreError) as e:
        context.flash("error", str(e))
    st.rerun()

if view == "mistakes":
    show_mistakes()
    st.stop()

if not quizzes:
    empty(f"{len(pending)} / {size}", t("quiz.empty", n=size - len(pending) % size))
    st.stop()

# --- テストの選択（未受験を優先）
options = [(q.number, d) for q in reversed(quizzes) for d in DIRECTIONS if q.part(d)]
by_no = {q.number: q for q in quizzes}


def fmt(o: tuple[int, str]) -> str:
    q = by_no[o[0]]
    a = q.last_attempt(o[1])
    state = f"{a.score}/{a.total} · {a.at[5:10].replace('-', '/')}" if a else t("quiz.untaken")
    return f"{qname(q)} · {labels.get(o[1], o[1])} · {state}"


first_open = next((o for o in options if not by_no[o[0]].last_attempt(o[1])), options[0])
with st.container(horizontal=True, vertical_alignment="center"):
    choice = st.selectbox(t("quiz.pick"), options, index=options.index(first_open), format_func=fmt,
                          key=f"quiz_pick_{lk}", label_visibility="collapsed", width=420)
    quiz = by_no[choice[0]]
    part = quiz.part(choice[1])
    assert part is not None
    kb = f"qz_{lk}_{quiz.number}_{part.direction}"
    res = ss.get(kb)  # 採点結果: {answers, marks, judged, comments, recorded}
    graded = res is not None
    words = [it for it in part.items if it.kind == "word"]
    sents = [it for it in part.items if it.kind == "sentence"]
    hints = any(b.hint for it in sents for b in it.blanks) or any(it.gloss or _spans(it) for it in sents)
    st.space("stretch")
    show_hint = st.toggle(t("quiz.hint"), key=f"{kb}_hint", disabled=not hints, help=t("quiz.hint_help"))
    with st.popover("", icon=":material/autorenew:", help=t("quiz.remake")):
        st.caption(t("quiz.remake_help"))
        remake = st.button(t("quiz.remake"), type="primary", icon=":material/autorenew:", key=f"remake_{lk}")
if remake:
    try:
        with st.spinner(t("quiz.remaking")):
            remake_quiz(store, settings, lang, quiz, primary=ctx.native.ja, labels=labels, s=ctx.llm(),
                        native_en=ctx.native.en)
        for k in [k for k in ss if str(k).startswith(f"qz_{lk}_{quiz.number}_")]:
            del ss[k]
        ctx.refresh()
        context.flash("success", t("quiz.remade", n=quiz.number))
    except (LLMError, StoreError) as e:
        context.flash("error", str(e))
    st.rerun()
eq = lang.answer_equivalents
if graded:  # 「正解にする」のチェックを判定に反映（描画より先に）
    for bid in res["marks"]:
        v = ss.get(f"{kb}_self_{bid}")
        if v is True and res["judged"].get(bid) != "ai":
            res["judged"][bid] = "self"
        elif v is False and res["judged"].get(bid) == "self":
            res["judged"].pop(bid)


def mark_cell(where, bid: str, it: Item, n: int) -> None:
    m = res["marks"].get(bid, "ng")
    judged = res["judged"].get(bid)
    sym = MARK["ok"] if judged else MARK[m]
    note = {"self": t("quiz.by_self"), "ai": t("quiz.by_ai")}.get(judged or "", t("quiz.near") if m == "near" else "")
    comment = res["comments"].get(bid, "")
    right = "" if m == "ok" else f'<div class="cor">{_answer_line(it, n)}</div>'
    where.html(f'<div class="mk {m if not judged else "ok"}"><span class="sym">{sym}</span>'
               f'<span class="nt">{esc(note)}</span></div>{right}'
               + (f'<div class="cm">{esc(comment)}</div>' if comment else ""))
    if m != "ok" and not res.get("recorded"):
        where.checkbox(t("quiz.self_ok"), key=f"{kb}_self_{bid}", value=judged == "self", help=t("quiz.self_ok_help"))


def answer_cell(where, bid: str, name: str) -> None:
    if graded:
        a = res["answers"].get(bid, "")
        where.html(f'<div class="ua">{esc(a) if a else "<span class=dim>—</span>"}</div>')
    else:
        where.text_input(name, key=f"{kb}_a_{bid}", label_visibility="collapsed", placeholder=t("quiz.answer"))


def questions() -> None:
    if words:
        label(labels.get(part.direction, ""))
        for i, it in enumerate(words, 1):
            bid = blank_id(it, 1)
            a, b, c = st.columns([1.15, 1, 1.1], vertical_alignment="top")
            a.html(f'<div class="qp"><span class="qn">{i:02d}</span>{esc(it.prompt)}</div>')
            answer_cell(b, bid, it.prompt)
            if graded:
                mark_cell(c, bid, it, 1)
    if sents:
        label(t("quiz.sentences"))
        for i, it in enumerate(sents, 1):
            st.html(f'<div class="qs"><span class="qn">{i:02d}</span><div>{_sentence_html(it, show_hint)}</div></div>')
            for n, bl in enumerate(it.blanks, 1):
                bid = blank_id(it, n)
                a, b, c = st.columns([1.15, 1, 1.1], vertical_alignment="top")
                hint = f'<span class="hint">{esc(bl.hint)}</span>' if show_hint and bl.hint else ""
                a.html(f'<div class="bln"><span class="an">{n}</span>{hint}</div>')
                answer_cell(b, bid, f"{it.id} {n}")
                if graded:
                    mark_cell(c, bid, it, n)


# --- 出題（採点前はフォーム、採点後は結果）
submitted = False
if graded:
    questions()
else:
    with st.form(kb + "_form", enter_to_submit=False, border=False):
        questions()
        submitted = st.form_submit_button(t("quiz.grade"), type="primary", icon=":material/done_all:")

if submitted:
    answers = {blank_id(it, n): str(ss.get(f"{kb}_a_{blank_id(it, n)}", "") or "")
               for it in part.items for n, _ in enumerate(it.blanks, 1)}
    ss[kb] = {"answers": answers, "marks": grade(part, answers, eq), "judged": {}, "comments": {}, "recorded": False}
    st.rerun()
if not graded:
    st.stop()

# --- 集計
total = part.total
got = score(part, res["marks"], res["judged"])
w_ids = [blank_id(it, 1) for it in words]
w_got = sum(1 for b in w_ids if res["marks"].get(b) == "ok" or b in res["judged"])
wrong = [b for b, m in res["marks"].items() if m != "ok" and b not in res["judged"]]
st.html(f'<div class="score"><span class="big">{got}</span><span class="of">/ {total}</span>'
        f'<span class="brk">{esc(t("quiz.breakdown", w=w_got, wt=len(w_ids), s=got - w_got, st=total - len(w_ids)))}</span></div>')
with st.container(horizontal=True):
    if st.button(t("quiz.ai_judge", n=len(wrong)), disabled=not wrong or res.get("recorded"), icon=":material/psychology:",
                 help=t("quiz.ai_judge_help")):
        try:
            with st.spinner(t("quiz.judging")):
                verdicts = ai_judge(quiz, part, res["answers"], wrong, lang, ctx.llm(),
                                    native=(ctx.native.ja, ctx.native.en))
            for bid, v in verdicts.items():
                res["comments"][bid] = v.comment
                if v.correct:
                    res["judged"][bid] = "ai"
            st.rerun()
        except LLMError as e:
            st.error(str(e))
    if st.button(t("quiz.retry"), icon=":material/replay:"):
        for k in [k for k in ss if str(k).startswith(kb)]:
            del ss[k]
        st.rerun()
    st.space("stretch")
    if st.button(t("quiz.record") if not res.get("recorded") else t("quiz.recorded"), type="primary",
                 icon=":material/check:", disabled=res.get("recorded", False), help=t("quiz.record_help")):
        att = Attempt(direction=part.direction, at=now_iso(), answers=res["answers"], marks=res["marks"],
                      judged=dict(res["judged"]), score=got, total=total)
        try:
            store.record_attempt(quiz, att)
            res["recorded"] = True
            ctx.refresh()
            context.flash("success", t("quiz.recorded_toast", got=got, total=total))
        except StoreError as e:
            context.flash("error", str(e))
        st.rerun()

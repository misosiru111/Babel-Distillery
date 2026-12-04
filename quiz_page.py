"""確認テストの画面（app.py の「確認テスト」モード）。"""

from __future__ import annotations

import html
import re
from typing import Callable

import streamlit as st

from core.config_loader import LanguageConfig, Settings
from core.llm_analyzer import LLMError, LLMSettings
from core.obsidian_writer import VaultError, tests_subdir
from core.quiz import (
    DIRECTIONS,
    Attempt,
    Item,
    Quiz,
    ai_judge,
    blank_id,
    create_due_quizzes,
    grade,
    now_iso,
    record_attempt,
    score,
    shown_alternatives,
)
from core.vocab import WordInfo

esc = html.escape
MARK = {"ok": ("○", "正解"), "near": ("△", "惜しい"), "ng": ("×", "")}


def _label(text: str) -> None:
    st.markdown(f'<div class="label">{esc(text)}</div>', unsafe_allow_html=True)


def _template_html(template: str) -> str:
    return re.sub(r"\{(\d+)\}", lambda m: f'<span class="bl">{m.group(1)}</span>', esc(template))


def _answer_line(it: Item, n: int) -> str:
    b = it.blanks[n - 1]
    alts = shown_alternatives(b)
    alt = f'<span class="alt"> / {esc(" / ".join(alts))}</span>' if alts else ""
    return f'<span class="ans">{esc(b.answer)}</span>{alt}'


def render(
    *,
    settings: Settings,
    lang: LanguageConfig,
    vault_root: str,
    vault_ok: bool,
    llm: LLMSettings,
    labels: dict[str, str],
    primary_name: str,
    index: dict[str, WordInfo],
    quizzes: list[Quiz],
    pending: list[WordInfo],
    refresh: Callable[[], None],
) -> None:
    ss = st.session_state
    size = settings.quiz_batch_size
    st.markdown(
        f'<div class="step"><span class="num">QZ</span><span class="ttl">確認テスト</span>'
        f'<span class="sub">新出単語 {size} 語ごと · {esc(labels["to_primary"])} と {esc(labels["to_target"])} の記述式</span></div>',
        unsafe_allow_html=True,
    )
    if not vault_ok:
        st.markdown('<div class="empty">サイドバーで Obsidian Vault のパスを設定してください。</div>', unsafe_allow_html=True)
        return

    # --- 作成待ち
    if len(pending) >= size:
        c1, c2 = st.columns([3, 1.6])
        c1.markdown(f'<div class="meta" style="padding-top:.6rem">未テストの新出単語が {len(pending)} 語あります'
                    f'（{len(pending) // size} 回分）。</div>', unsafe_allow_html=True)
        if c2.button(f"確認テストを作成（{size} 語）", type="primary", width="stretch"):
            try:
                with st.spinner(f"{llm.model} で確認テストを作成中…"):
                    made = create_due_quizzes(vault_root, settings, lang, primary=primary_name, labels=labels, s=llm,
                                              limit=1)
                refresh()
                ss.flash = ("success", f"{made[0].id} を作成しました。") if made else ("info", "作成するテストはありません。")
            except (LLMError, VaultError) as e:
                ss.flash = ("error", f"確認テストを作成できませんでした: {e}")
            st.rerun()

    if not quizzes:
        left = size - len(pending) % size
        st.markdown(
            f'<div class="empty">新出単語が {size} 語たまると、ここに確認テストができます（あと {left} 語）。<br>'
            f'解析した文章を保存すると、Vault にまだない語が新出単語として登録されます。</div>',
            unsafe_allow_html=True,
        )
        return

    # --- テストの選択（未受験を優先）
    options = [(q.number, d) for q in reversed(quizzes) for d in DIRECTIONS if q.part(d)]
    by_no = {q.number: q for q in quizzes}

    def fmt(o: tuple[int, str]) -> str:
        q = by_no[o[0]]
        a = q.last_attempt(o[1])
        state = f"{a.score}/{a.total}（{a.at[5:10].replace('-', '/')}）" if a else "未受験"
        return f"{q.id} · {q.labels.get(o[1], o[1])} · {state}"

    first_open = next((o for o in options if not by_no[o[0]].last_attempt(o[1])), options[0])
    choice = st.selectbox("テスト", options, index=options.index(first_open), format_func=fmt,
                          key=f"quiz_pick_{lang.language_name}", label_visibility="collapsed")
    quiz = by_no[choice[0]]
    part = quiz.part(choice[1])
    assert part is not None
    kb = f"qz_{lang.language_name}_{quiz.number}_{part.direction}"
    res = ss.get(kb)  # 採点結果: {answers, marks, judged, comments, recorded}
    graded = res is not None
    eq = lang.answer_equivalents
    if graded:  # 「正解にする」のチェックを判定に反映（描画より先に）
        for bid in res["marks"]:
            v = ss.get(f"{kb}_self_{bid}")
            if v is True and res["judged"].get(bid) != "ai":
                res["judged"][bid] = "self"
            elif v is False and res["judged"].get(bid) == "self":
                res["judged"].pop(bid)

    words = [it for it in part.items if it.kind == "word"]
    sents = [it for it in part.items if it.kind == "sentence"]
    hints = any(b.hint for it in sents for b in it.blanks)
    c1, c2 = st.columns([3, 1])
    c1.markdown(
        f'<div class="meta" style="padding-top:.5rem">{esc(tests_subdir(settings, quiz.language))}/{esc(quiz.id)}.md · '
        f'作成 {esc(quiz.created[:10])} · 単語 {len(words)} 問・文 {len(sents)} 問</div>', unsafe_allow_html=True)
    show_hint = c2.toggle("ヒント", key=f"{kb}_hint", disabled=not hints, help="文の空欄に文法情報のヒントを表示します")

    def mark_cell(where, bid: str, it: Item, n: int) -> None:
        m = res["marks"].get(bid, "ng")
        judged = res["judged"].get(bid)
        sym, word = MARK["ok"] if judged else MARK[m]
        note = {"self": "自己判定で正解", "ai": "AI 判定で正解"}.get(judged or "", word)
        comment = res["comments"].get(bid, "")
        right = "" if m == "ok" else f'<div class="cor">{_answer_line(it, n)}</div>'
        where.markdown(
            f'<div class="mk {m if not judged else "ok"}"><span class="sym">{sym}</span>'
            f'<span class="nt">{esc(note)}</span></div>{right}'
            + (f'<div class="cm">{esc(comment)}</div>' if comment else ""),
            unsafe_allow_html=True,
        )
        if m != "ok" and not res.get("recorded"):
            where.checkbox("正解にする", key=f"{kb}_self_{bid}", value=judged == "self",
                           help="表記ゆれ・言い換えなどで、自分の答えも正しいと判断したとき")

    def answer_cell(where, bid: str, placeholder_label: str) -> None:
        if graded:
            a = res["answers"].get(bid, "")
            where.markdown(f'<div class="ua">{esc(a) if a else "<span class=dim>（無回答）</span>"}</div>',
                           unsafe_allow_html=True)
        else:
            where.text_input(placeholder_label, key=f"{kb}_a_{bid}", label_visibility="collapsed", placeholder="答え")

    def questions() -> None:
        if words:
            _label(f"単語 — {quiz.labels.get(part.direction, '')}")
            for i, it in enumerate(words, 1):
                bid = blank_id(it, 1)
                a, b, c = st.columns([1.15, 1, 1.1], vertical_alignment="top")
                a.markdown(f'<div class="qp"><span class="qn">{i:02d}</span>{esc(it.prompt)}</div>',
                           unsafe_allow_html=True)
                answer_cell(b, bid, it.prompt)
                if graded:
                    mark_cell(c, bid, it, 1)
        if sents:
            _label("文 — 空欄に入る語を書く")
            for i, it in enumerate(sents, 1):
                st.markdown(
                    f'<div class="qs"><span class="qn">{i:02d}</span><div><div class="src">{esc(it.prompt)}</div>'
                    f'<div class="tpl">{_template_html(it.template)}</div></div></div>',
                    unsafe_allow_html=True,
                )
                for n, bl in enumerate(it.blanks, 1):
                    bid = blank_id(it, n)
                    a, b, c = st.columns([1.15, 1, 1.1], vertical_alignment="top")
                    hint = f'<span class="hint">{esc(bl.hint)}</span>' if show_hint and bl.hint else ""
                    a.markdown(f'<div class="bln"><span class="bl">{n}</span>{hint}</div>', unsafe_allow_html=True)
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
            submitted = st.form_submit_button("採点する", type="primary")

    if submitted:
        answers = {blank_id(it, n): str(ss.get(f"{kb}_a_{blank_id(it, n)}", "") or "")
                   for it in part.items for n, _ in enumerate(it.blanks, 1)}
        ss[kb] = {"answers": answers, "marks": grade(part, answers, eq), "judged": {}, "comments": {},
                  "recorded": False}
        st.rerun()
    if not graded:
        return

    # --- 集計
    total = part.total
    got = score(part, res["marks"], res["judged"])
    w_ids = [blank_id(it, 1) for it in words]
    w_got = sum(1 for b in w_ids if res["marks"].get(b) == "ok" or b in res["judged"])
    s_total = total - len(w_ids)
    s_got = got - w_got
    wrong = [b for b, m in res["marks"].items() if m != "ok" and b not in res["judged"]]

    st.markdown(
        f'<div class="score"><span class="big">{got}</span><span class="of">/ {total}</span>'
        f'<span class="brk">単語 {w_got}/{len(w_ids)} · 文 {s_got}/{s_total}</span></div>',
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns([1.3, 1.3, 1.6])
    if c1.button(f"AI に再判定（{len(wrong)} 問）", width="stretch", disabled=not wrong or res.get("recorded"),
                 help="照合できなかった解答が、言い換えや表記ゆれとして正しいかを LLM に判定してもらいます"):
        try:
            with st.spinner("判定中…"):
                verdicts = ai_judge(quiz, part, res["answers"], wrong, lang, llm)
            for bid, v in verdicts.items():
                res["comments"][bid] = v.comment
                if v.correct:
                    res["judged"][bid] = "ai"
            st.rerun()
        except LLMError as e:
            st.error(str(e))
    if c2.button("もう一度解く", width="stretch"):
        for k in [k for k in ss if str(k).startswith(kb)]:
            del ss[k]
        st.rerun()
    if c3.button("結果を記録" if not res.get("recorded") else "記録済み", type="primary", width="stretch",
                 disabled=res.get("recorded", False),
                 help=f"{tests_subdir(settings, quiz.language)}/{quiz.id}.md の「{settings.headings.test_log}」に追記します"):
        att = Attempt(direction=part.direction, at=now_iso(), answers=res["answers"], marks=res["marks"],
                      judged=dict(res["judged"]), score=got, total=total)
        try:
            rel = record_attempt(vault_root, settings, quiz, att)
            res["recorded"] = True
            refresh()
            ss.flash = ("success", f"記録しました（{got}/{total}）→ {rel}")
        except VaultError as e:
            ss.flash = ("error", str(e))
        st.rerun()

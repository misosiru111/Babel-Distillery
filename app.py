"""Babel Distillery — エントリーポイント。

    streamlit run app.py

初回（configs/profile.yaml が無いとき）は初期設定を、それ以外はホーム・読む・単語・文法・確認テスト・設定の
各画面を上部のナビゲーションで切り替える。
"""

from __future__ import annotations

import streamlit as st

from core.i18n import t
from ui import context, style

# タブの題は画面ごと（st.Page の title）にする
st.set_page_config(page_icon=":material/water_drop:", layout="wide", initial_sidebar_state="collapsed")

ctx = context.build()
ss = st.session_state

# --- 初期設定（プロフィールが無いとき・やり直すとき）
if context.needs_setup():
    style.inject("narrow")
    st.navigation([st.Page("app_pages/setup.py", title=t("nav.setup"), icon=":material/waving_hand:")],
                  position="hidden").run()
    st.stop()

# --- 起動時のタイトル（セッションの最初の 1 回）
if not ss.get("_splashed"):
    ss["_splashed"] = True
    style.splash()

home = st.Page("app_pages/home.py", title=t("nav.home"), icon=":material/public:", default=True,
               help=t("nav.home_help"))
read = st.Page("app_pages/read.py", title=t("nav.read"), icon=":material/auto_stories:", help=t("nav.read_help"))
words = st.Page("app_pages/words.py", title=t("nav.words"), icon=":material/dictionary:", help=t("nav.words_help"))
grammar = st.Page("app_pages/grammar.py", title=t("nav.grammar"), icon=":material/account_tree:",
                  help=t("nav.grammar_help"))
quiz = st.Page("app_pages/quiz.py", title=t("nav.quiz"), icon=":material/task_alt:", help=t("nav.quiz_help"))
settings = st.Page("app_pages/settings.py", title=t("nav.settings"), icon=":material/settings:",
                   help=t("nav.settings_help"))
page = st.navigation([home, read, words, grammar, quiz, settings], position="top")

# --- 画面の幅（ホームは地図を画面いっぱいに、設定は読みやすい幅、ほかは「全幅」の切り替え）
if "wide" not in ss:
    ss["wide"] = st.query_params.get("wide") != "0"


def _remember_wide() -> None:
    if ss["wide"]:
        st.query_params.pop("wide", None)
    else:
        st.query_params["wide"] = "0"


learning_page = page.url_path in (read.url_path, words.url_path, grammar.url_path, quiz.url_path)
style.inject("full" if page.url_path == home.url_path else "narrow" if page.url_path == settings.url_path
             else "wide" if ss["wide"] else "")

# --- 学ぶ言語の切り替えと「全幅」（学習の画面だけ）
if learning_page:
    if not ctx.languages:
        st.info(t("app.no_language"), icon=":material/translate:")
        st.page_link(settings, label=t("nav.settings"), icon=":material/settings:")
        st.stop()
    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", key="topbar"):
        if len(ctx.languages) > 1:
            ctx.lang_key = st.selectbox(
                t("app.language"), list(ctx.languages), key="lang", persist_state="session",
                format_func=ctx.name, label_visibility="collapsed", icon=":material/translate:", width=230,
            )
        st.toggle(t("app.wide"), key="wide", on_change=_remember_wide, help=t("app.wide_help"), persist_state="session")

context.show_flash()
for w in ctx.settings.warnings + ctx.lang_errors:
    st.caption(w)
page.run()

"""モノトーンの見た目（色・フォント・角丸は .streamlit/config.toml、ここでは独自の要素だけ）と、起動時のタイトル。"""

from __future__ import annotations

import html

import streamlit as st

from core.i18n import t

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@200;300;400;500;600&family=Noto+Sans+JP:wght@300;400;500&family=JetBrains+Mono:wght@400;500&display=swap');

:root {
  --ink: #111111; --ink-2: #3a3a3a; --mute: #8a8a8a; --line: #e4e4e4; --paper: #ffffff; --wash: #f6f6f6;
  --mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
}
html, body, .stApp { font-feature-settings: "palt" 1, "ss01" 1; -webkit-font-smoothing: antialiased; }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stStatusWidget"] { display: none !important; }
.block-container { max-width: 1120px; }
h1, h2, h3 { letter-spacing: -0.01em; }

/* ---- buttons ---- */
button[data-testid="stBaseButton-secondary"] { background: var(--paper); border: 1px solid var(--ink); color: var(--ink); }
button[data-testid="stBaseButton-secondary"]:hover { background: var(--ink); color: var(--paper); border-color: var(--ink); }
button[data-testid="stBaseButton-secondary"]:hover p, button[data-testid="stBaseButton-secondary"]:hover span { color: var(--paper); }
button p { letter-spacing: .02em; }
textarea { font-size: .98rem !important; line-height: 1.75 !important; }

/* ---- small parts ---- */
.label { font-family: var(--mono); font-size: 10.5px; letter-spacing: .14em; text-transform: uppercase; color: var(--mute); margin: 1.2rem 0 .4rem 0; }
.meta { font-family: var(--mono); font-size: 11px; color: var(--mute); }
.empty { color: var(--mute); font-size: .9rem; padding: 2.4rem 0; text-align: center; }
.empty b { display: block; font-size: 2rem; font-weight: 200; color: #c8c8c8; letter-spacing: .1em; margin-bottom: .4rem; }

/* ---- top bar ---- */
.st-key-topbar { min-height: 0; }

/* ---- splash ---- */
.st-key-splash { position: fixed; inset: 0; z-index: 1000000; pointer-events: none; }
.splash { position: fixed; inset: 0; background: var(--paper); display: flex; flex-direction: column;
  align-items: center; justify-content: center; animation: sp-out .7s ease 1.9s forwards; }
.splash .mark { font-family: var(--mono); font-size: clamp(28px, 5vw, 54px); letter-spacing: .42em; line-height: 1.35;
  color: var(--ink); text-align: center; padding-left: .42em; }
.splash .mark span { display: block; opacity: 0; animation: sp-in .9s cubic-bezier(.2,.7,.2,1) forwards; }
.splash .mark span + span { animation-delay: .18s; }
.splash .rule { width: 0; height: 1px; background: var(--ink); margin: 1.6rem 0 1.1rem; animation: sp-rule .9s ease .35s forwards; }
.splash .tag { font-size: .95rem; color: var(--mute); letter-spacing: .04em; opacity: 0; animation: sp-fade .8s ease .6s forwards; }
@keyframes sp-in { from { opacity: 0; transform: translateY(14px); letter-spacing: .6em; } to { opacity: 1; transform: none; } }
@keyframes sp-rule { to { width: 180px; } }
@keyframes sp-fade { to { opacity: 1; } }
@keyframes sp-out { to { opacity: 0; visibility: hidden; } }
@media (prefers-reduced-motion: reduce) { .splash { animation-duration: .01s; animation-delay: .8s; }
  .splash * { animation-duration: .01s !important; animation-delay: 0s !important; } }

/* ---- setup ---- */
.su-mark { font-family: var(--mono); font-size: 13px; letter-spacing: .38em; color: var(--ink); line-height: 1.6; margin: 2.2rem 0 1.6rem; }
.su-big { font-size: 2.3rem; font-weight: 200; letter-spacing: -.02em; line-height: 1.2; color: var(--ink); margin: 0 0 .5rem; }
.su-sub { color: var(--mute); font-size: .95rem; margin-bottom: 1.8rem; }
.su-dots { display: flex; gap: 6px; margin: 1.6rem 0 1.4rem; }
.su-dots i { width: 22px; height: 2px; background: var(--line); }
.su-dots i.on { background: var(--ink); }
.su-q { font-size: 1.5rem; font-weight: 300; color: var(--ink); margin: 0 0 1rem; }

/* ---- read: quiz-like prompts ---- */
.qp { display: flex; gap: .8rem; align-items: baseline; padding-top: .35rem; font-family: 'Inter', 'Noto Sans JP', serif; font-size: 1.18rem; line-height: 1.45; }
.qn { font-family: var(--mono); font-size: 11px; color: var(--mute); min-width: 1.4rem; flex: none; }
.qs { display: flex; gap: .8rem; align-items: baseline; margin: 1.1rem 0 .4rem; padding-top: .9rem; border-top: 1px solid var(--line); }
.qs .src { font-family: 'Inter', 'Noto Sans JP', serif; font-size: 1.35rem; line-height: 2.3; }
.qs .tpl, .tpl { font-size: 1rem; color: var(--ink-2); margin-top: .1rem; line-height: 2.4; }
.gl { font-size: .82rem; color: var(--mute); margin-top: .1rem; }
/* 空欄: 下線と、その上の番号（文の中の語句 .cz / 訳文の枠の空欄 .bk） */
.cz { position: relative; border-bottom: 2px solid var(--ink); padding-bottom: 1px; margin: 0 .14em; }
.bk { position: relative; display: inline-block; min-width: 3.2em; height: 1em; margin: 0 .25em; border-bottom: 2px solid var(--ink); vertical-align: -0.15em; }
.cz i, .bk i { position: absolute; left: 50%; top: -1.25em; transform: translateX(-50%); font-family: var(--mono); font-size: 10.5px; font-style: normal; line-height: 1; color: var(--ink); }
/* 答えの欄の番号（文の空欄の番号と対応） */
.an { display: inline-flex; align-items: center; justify-content: center; width: 1.6em; height: 1.6em; border: 1px solid var(--ink); border-radius: 50%; font-family: var(--mono); font-size: 11px; color: var(--ink); flex: none; }
.bln { display: flex; gap: .7rem; align-items: center; padding: .5rem 0 0 2.2rem; }
.bln .hint { font-size: .8rem; color: var(--mute); }
.ua { padding-top: .45rem; font-size: 1.02rem; }
.ua .dim { color: var(--mute); font-size: .86rem; }
.mk { display: flex; align-items: baseline; gap: .55rem; padding-top: .3rem; }
.mk .sym { font-size: 1.25rem; width: 1.2rem; text-align: center; line-height: 1.3; }
.mk.ok .sym { color: var(--ink); }
.mk.near .sym { color: var(--ink-2); }
.mk.ng .sym { color: var(--mute); }
.mk .nt { font-family: var(--mono); font-size: 10.5px; letter-spacing: .06em; color: var(--mute); }
.cor { font-size: .9rem; color: var(--ink); margin: .05rem 0 .1rem 1.75rem; }
.cor .alt { color: var(--mute); font-size: .8rem; }
.cm { font-size: .78rem; color: var(--mute); margin: .1rem 0 .2rem 1.75rem; }
.score { display: flex; align-items: baseline; gap: .6rem; border-top: 1px solid var(--ink); margin: 2.2rem 0 1rem; padding-top: 1rem; }
.score .big { font-size: 2.6rem; font-weight: 300; letter-spacing: -.02em; line-height: 1; }
.score .of { font-size: 1.1rem; color: var(--mute); }
.score .brk { margin-left: auto; font-family: var(--mono); font-size: 11px; color: var(--mute); }

/* ---- home: languages ---- */
.lgs { border-top: 1px solid var(--line); }
.lg { display: grid; grid-template-columns: 170px 92px 110px 1fr; gap: 1rem; align-items: baseline; padding: .6rem 0; border-bottom: 1px solid var(--line); font-size: .9rem; }
.lg .nm { color: var(--ink); font-weight: 500; }
.lg .stg { font-size: .84rem; color: var(--ink); }
.lg .dt { font-size: .8rem; color: var(--mute); }
.lg .gauge { align-self: start; margin-top: .5rem; }
.gauge { display: flex; gap: 3px; }
.gauge s { position: relative; flex: 1; height: 5px; background: var(--line); text-decoration: none; }
.gauge s i { position: absolute; left: 0; top: 0; bottom: 0; background: var(--ink); }

/* ---- words ---- */
.wd-h { display: flex; align-items: baseline; gap: 1rem; flex-wrap: wrap; border-top: 1px solid var(--ink); padding-top: 1rem; margin: 1.6rem 0 .2rem; }
.wd-h .lm { font-size: 1.7rem; font-weight: 500; letter-spacing: -.01em; color: var(--ink); }
.wd-h .ps { font-family: var(--mono); font-size: 11px; color: var(--mute); }
.wd-h .mn { font-size: 1rem; color: var(--ink-2); }
.wd-h .no { margin-left: auto; font-family: var(--mono); font-size: 11px; color: var(--mute); }
.wf div { display: grid; grid-template-columns: minmax(6rem, 9rem) 1fr auto 3rem; gap: .8rem; padding: .35rem 0; border-bottom: 1px solid var(--line); font-size: .86rem; align-items: baseline; }
.wf b { font-weight: 500; color: var(--ink); }
.wf .pd { font-size: .76rem; color: var(--mute); }
.wf .n { font-family: var(--mono); font-size: 11px; color: var(--mute); text-align: right; }
.wx > div, .gx > div { padding: .6rem 0; border-bottom: 1px solid var(--line); }
.wx .s, .gx .e { font-family: 'Inter', 'Noto Sans JP', serif; font-size: 1.02rem; color: var(--ink); line-height: 1.55; }
.wx .t, .gx .x { font-size: .86rem; color: var(--ink-2); margin-top: .15rem; }
.wx .m, .gx .m { font-size: .76rem; color: var(--mute); margin-top: .2rem; }
.wt { display: flex; flex-wrap: wrap; gap: .3rem .9rem; font-family: var(--mono); font-size: 11.5px; color: var(--ink); }
.wt .ng { color: var(--mute); }
.wr { padding: .45rem 0; border-bottom: 1px solid var(--line); font-size: .9rem; }
.wr span { color: var(--ink-2); font-size: .84rem; }
.wr .c, .wr .f { font-size: .8rem; color: var(--ink-2); margin-top: .15rem; }
.wr .f { color: var(--mute); }

/* ---- 読み上げ ---- */
.say { display: inline-flex; align-items: center; gap: .35rem; border: 0; background: none; margin: 0; padding: .2rem;
  cursor: pointer; color: var(--mute); font: inherit; line-height: 1; border-radius: 2px; }
.say:hover { color: var(--ink); }
.say.on, .say.cur { color: var(--ink); background: var(--wash); }
.say i { font-family: 'Material Symbols Rounded'; font-style: normal; font-weight: 400; font-size: 18px; line-height: 1;
  font-feature-settings: 'liga'; -webkit-font-smoothing: antialiased; }
.say.on i, .say.cur i { animation: say-pulse 1s ease-in-out infinite; }
@keyframes say-pulse { 50% { opacity: .3; } }
.ip .no .say { display: flex; margin: .5rem 0 0 -.2rem; }
.say-all { border: 1px solid var(--line); padding: .4rem .65rem; font-size: .85rem; color: var(--ink-2); }
.say-note { position: fixed; left: 50%; bottom: 1.6rem; transform: translateX(-50%); z-index: 1000; max-width: 34rem;
  background: var(--ink); color: var(--paper); font-size: .82rem; line-height: 1.6; padding: .55rem .9rem; border-radius: 2px; }
.st-key-ttsbox { display: none; }

/* ---- grammar ---- */
/* 左の目次: 本文をスクロールしても画面に残り、目次だけを別にスクロールできる。
   Streamlit は keyed コンテナを同じ高さの枠で包むので、sticky はその枠（.st-key-grow の子）に付ける。
   上端は、本文に重なる上部のナビゲーション（約 56px）の下にそろえる。検索欄は動かさず、見出しの一覧だけを
   スクロールする。一覧の高さは、最初の位置（上部の行と検索欄の下）から画面に収まる分にして、
   本文が短いときに目次が上に押し出されないようにする */
.st-key-grow > div:has(> .st-key-gtoc) { position: sticky; top: var(--gtoc-top, 4.25rem); align-self: flex-start; flex-shrink: 0; }
.st-key-gtoc_list { max-height: calc(100vh - 13rem); overflow-y: auto; overscroll-behavior: contain;
  padding-right: .6rem; scrollbar-width: thin; scrollbar-color: var(--mute) transparent; }
@media (max-width: 760px) {
  .st-key-grow > div:has(> .st-key-gtoc) { position: static; width: 100%; }
  .st-key-gtoc { width: 100% !important; }
  .st-key-gtoc_list { max-height: 45vh; }
}
.gch { font-family: var(--mono); font-size: 10.5px; letter-spacing: .14em; text-transform: uppercase; color: var(--mute); margin: 1rem 0 .1rem; }
[class*="st-key-gi_"] button { min-height: 0; padding: .12rem 0; justify-content: flex-start; text-align: left; }
[class*="st-key-gi_"] button p { font-size: .86rem; color: var(--ink-2); letter-spacing: 0; white-space: normal; overflow: visible; text-overflow: clip; text-align: left; }
[class*="st-key-gi_"] button div { overflow: visible; max-width: 100%; }
[class*="st-key-gi_"] button:hover p { color: var(--ink); text-decoration: underline; }
[class*="st-key-gi_"] { margin-bottom: -.7rem; }
.gh { border-top: 1px solid var(--ink); padding-top: .9rem; display: flex; align-items: baseline; gap: 1rem; flex-wrap: wrap; }
.gh .c { font-family: var(--mono); font-size: 11px; letter-spacing: .08em; color: var(--mute); }
.gh .t { font-size: 1.35rem; font-weight: 500; color: var(--ink); }
.ga { color: var(--ink-2); font-size: .9rem; line-height: 1.8; margin: .6rem 0 1rem; max-width: 52rem; }
table.pd { border-collapse: collapse; margin: .4rem 0 1.4rem; font-size: .92rem; width: auto; border: none; }
table.pd caption { caption-side: top; text-align: left; font-size: .8rem; color: var(--mute); padding: 0 0 .35rem; }
table.pd th { font-weight: 400; font-size: .76rem; color: var(--mute); padding: .3rem .9rem .3rem 0; text-align: left; border: none; border-bottom: 1px solid var(--line); background: none; }
table.pd td { padding: .35rem .9rem .35rem 0; border: none; border-bottom: 1px solid var(--line); font-family: 'Inter', serif; color: var(--ink-2); vertical-align: top; }
table.pd td b { color: var(--ink); font-weight: 600; }
table.pd td.met { background: var(--ink); color: #f2f2f2; padding-left: .5rem; }
table.pd td.met b { color: #fff; }
table.pd td span { display: block; font-family: var(--mono); font-size: 10.5px; color: #c8c8c8; margin-top: .15rem; }
.gw { display: flex; flex-wrap: wrap; gap: .4rem 1.4rem; font-size: .86rem; color: var(--ink-2); }
.gw b { color: var(--ink); font-weight: 500; }

/* ---- mistakes ---- */
.mz { border-top: 1px solid var(--ink); padding: .7rem 0 .2rem; margin-top: .8rem; }
.mz-h { display: flex; align-items: baseline; gap: 1rem; }
.mz-h b { font-size: 1.1rem; font-weight: 500; color: var(--ink); }
.mz-h span { font-family: var(--mono); font-size: 11px; color: var(--mute); }
.mz-k, .mz-i { display: grid; grid-template-columns: 2fr 1.1fr 1.1fr 1.4fr; gap: .8rem; align-items: baseline; }
.mz-k { font-family: var(--mono); font-size: 10px; letter-spacing: .1em; color: var(--mute); margin-top: .45rem; padding-bottom: .2rem; border-bottom: 1px solid var(--line); }
.mz-i { padding: .45rem 0; border-bottom: 1px solid var(--line); font-size: .9rem; }
.mz-i .q { line-height: 2.2; }
.mz-i .ctx { display: block; font-size: .78rem; color: var(--mute); margin-top: .1rem; line-height: 2.2; }
.mz-i .a { color: var(--mute); }
.mz-i .c { color: var(--ink); font-weight: 500; }
.mz-i .w { font-family: var(--mono); font-size: 10.5px; color: var(--mute); }
</style>
"""

WIDE = "<style>.block-container { max-width: none; padding-left: 2.2rem; padding-right: 2.2rem; }</style>"
FULL = "<style>.block-container { max-width: none; padding-left: 1.5rem; padding-right: 1.5rem; }</style>"
NARROW = "<style>.block-container { max-width: 820px; }</style>"


def inject(width: str = "") -> None:
    st.html(CSS + {"wide": WIDE, "full": FULL, "narrow": NARROW}.get(width, ""))


def splash() -> None:
    """起動時のタイトル（セッションの最初の 1 回だけ。2 秒ほどで消え、操作の邪魔はしない）。"""
    with st.container(key="splash"):
        st.html(
            '<div class="splash" aria-hidden="true"><div class="mark"><span>BABEL</span><span>DISTILLERY</span></div>'
            f'<div class="rule"></div><div class="tag">{html.escape(t("app.tagline"))}</div></div>'
        )


def label(text: str) -> None:
    st.html(f'<div class="label">{html.escape(text)}</div>')


def empty(mark: str, text: str) -> None:
    st.html(f'<div class="empty"><b>{html.escape(mark)}</b>{html.escape(text)}</div>')

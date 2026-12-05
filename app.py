"""Babel-Distillery — メイン UI / ワークフロー制御。

    streamlit run app.py
"""

from __future__ import annotations

import html
import re
import uuid

import pandas as pd
import streamlit as st

import home_page
import quiz_page
from core.config_loader import ConfigError, LanguageConfig, Settings, list_languages, load_settings
from core.llm_analyzer import AnalysisResult, LLMError, LLMSettings, analyze, list_models, normalize
from core.interlinear import DEFAULT_LAYERS, LAYERS
from core.learner import KnownLanguage, default_subs, load_profile, load_registry, rank_known, save_profile
from core.interlinear import render as render_interlinear
from core.obsidian_writer import (
    VaultError,
    apply_plan,
    find_legacy_notes,
    grammar_subdir,
    migrate_legacy,
    texts_subdir,
    tests_subdir,
    words_subdir,
    list_text_notes,
    note_exists,
    plan_stack,
    render_text_section,
    resolve_vault,
    sanitize_filename,
)
from core.quiz import DIRECTIONS, create_due_quizzes, list_quizzes, tested_keys
from core.vocab import collect_entries, initial_flags, next_no, scan_words, untested, word_links

st.set_page_config(page_title="Babel-Distillery", page_icon="◼", layout="wide", initial_sidebar_state="expanded")

# ---------------------------------------------------------------------------
# Style — monotone / minimal
# ---------------------------------------------------------------------------
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600&family=Noto+Sans+JP:wght@300;400;500&family=JetBrains+Mono:wght@400;500&display=swap');

:root {
  --ink: #111111; --ink-2: #3a3a3a; --mute: #8a8a8a; --line: #e4e4e4; --paper: #ffffff; --wash: #f6f6f6;
  --mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
}
html, body, .stApp { font-feature-settings: "palt" 1, "ss01" 1; -webkit-font-smoothing: antialiased; }
#MainMenu, footer, [data-testid="stDecoration"], [data-testid="stStatusWidget"] { display: none !important; }
header[data-testid="stHeader"] { background: transparent; }
.block-container { max-width: 1120px; padding-top: 3.2rem; padding-bottom: 6rem; }

h1, h2, h3 { letter-spacing: -0.01em; }

/* ---- header ---- */
.eyebrow { font-family: var(--mono); font-size: 11px; letter-spacing: .16em; text-transform: uppercase; color: var(--mute); margin-bottom: .6rem; }
.hero { font-size: 2.1rem; font-weight: 300; letter-spacing: -0.025em; line-height: 1.15; margin: 0 0 .4rem 0; color: var(--ink); }
.hero b { font-weight: 600; }
.lede { color: var(--mute); font-size: .92rem; margin-bottom: 2.2rem; }

/* ---- progress ---- */
.progress { display: flex; gap: 0; margin: 0 0 .4rem 0; border-top: 1px solid var(--line); }
.progress div { flex: 1; padding: .7rem 0 0 0; font-family: var(--mono); font-size: 11px; letter-spacing: .1em; text-transform: uppercase; color: #bdbdbd; border-top: 2px solid transparent; margin-top: -1px; }
.progress div.on { color: var(--ink); border-top-color: var(--ink); }
.progress div.done { color: var(--ink-2); border-top-color: var(--ink-2); }

/* ---- step header ---- */
.step { display: flex; align-items: baseline; gap: 1rem; border-top: 1px solid var(--ink); padding-top: .9rem; margin: 2.2rem 0 1.1rem 0; }
.step .num { font-family: var(--mono); font-size: 12px; color: var(--ink); }
.step .ttl { font-size: 1.15rem; font-weight: 500; color: var(--ink); }
.step .sub { font-size: .82rem; color: var(--mute); margin-left: auto; }
.label { font-family: var(--mono); font-size: 10.5px; letter-spacing: .14em; text-transform: uppercase; color: var(--mute); margin: 1.4rem 0 .4rem 0; }

/* ---- sidebar ---- */
section[data-testid="stSidebar"] .brand { font-family: var(--mono); font-size: 12px; letter-spacing: .2em; line-height: 1.5; color: var(--ink); margin: .2rem 0 1.4rem 0; }
section[data-testid="stSidebar"] .label:first-of-type { margin-top: .4rem; }
.state { font-family: var(--mono); font-size: 11px; color: var(--mute); margin-top: -.4rem; }
.state.ok::before { content: "● "; color: var(--ink); }
.state.ng::before { content: "○ "; }

/* ---- buttons ---- */
button[data-testid="stBaseButton-secondary"] { background: var(--paper); border: 1px solid var(--ink); color: var(--ink); }
button[data-testid="stBaseButton-secondary"]:hover { background: var(--ink); color: var(--paper); border-color: var(--ink); }
button[data-testid="stBaseButton-secondary"]:hover p { color: var(--paper); }
button[data-testid="stBaseButton-primary"] { background: var(--ink); border: 1px solid var(--ink); color: var(--paper); }
button[data-testid="stBaseButton-primary"]:hover { background: var(--ink-2); border-color: var(--ink-2); }
button p { font-size: .86rem; letter-spacing: .02em; }

/* ---- inputs ---- */
textarea { font-size: .95rem !important; line-height: 1.7 !important; }
.source textarea, textarea[aria-label="原文"] { font-family: 'Inter', 'Noto Sans JP', serif; }

/* ---- badges / lists ---- */
.tag { display: inline-block; font-family: var(--mono); font-size: 10px; letter-spacing: .1em; padding: 1px 6px; border: 1px solid var(--ink); color: var(--ink); text-transform: uppercase; min-width: 54px; text-align: center; }
.tag.solid { background: var(--ink); color: var(--paper); }
.tag.dim { border-color: #c8c8c8; color: var(--mute); }
.rows { border-top: 1px solid var(--line); }
.row { display: grid; grid-template-columns: 78px 1fr auto; gap: .9rem; align-items: baseline; padding: .55rem 0; border-bottom: 1px solid var(--line); font-size: .88rem; }
.row .path { font-family: var(--mono); font-size: 12px; color: var(--ink); }
.row .note { color: var(--mute); font-size: .8rem; display: block; margin-top: .1rem; font-family: inherit; }
.row .stat { font-family: var(--mono); font-size: 11px; color: var(--mute); }
.chips { display: flex; flex-wrap: wrap; gap: .4rem .9rem; margin: .5rem 0 0 0; font-size: .82rem; color: var(--ink-2); }
.chips span.k { font-family: var(--mono); font-size: 10px; color: var(--mute); letter-spacing: .08em; margin-right: .3rem; }
.empty { color: var(--mute); font-size: .86rem; padding: 1.2rem 0; border-top: 1px solid var(--line); }
.meta { font-family: var(--mono); font-size: 11px; color: var(--mute); }

/* ---- tabs / expander ---- */
button[data-baseweb="tab"] p { font-family: var(--mono); font-size: 11px; letter-spacing: .1em; text-transform: uppercase; }
details summary p { font-size: .86rem; }

/* ---- markdown preview ---- */
.st-key-preview { border: 1px solid var(--line); padding: 1.2rem 1.4rem; }
.st-key-preview h2 { font-size: 1.05rem; font-weight: 600; padding: 0 0 .6rem 0; }
.st-key-preview h3 { font-size: .92rem; font-weight: 600; padding: 1rem 0 .3rem 0; }
.st-key-preview blockquote { border-left: 2px solid var(--ink); color: var(--ink-2); }
.st-key-preview table { font-size: .86rem; }
.st-key-preview th { background: var(--wash); font-weight: 500; }

/* ---- words meter (sidebar) ---- */
.meter .bar { height: 3px; background: var(--line); margin-top: .1rem; }
.meter .bar span { display: block; height: 100%; background: var(--ink); }
.meter .mt { font-family: var(--mono); font-size: 11px; color: var(--mute); margin-top: .5rem; line-height: 1.7; }
.meter .mt b { color: var(--ink); font-weight: 500; }

/* ---- quiz ---- */
.qp { display: flex; gap: .8rem; align-items: baseline; padding-top: .35rem; font-family: 'Inter', 'Noto Sans JP', serif; font-size: 1.18rem; line-height: 1.45; }
.qn { font-family: var(--mono); font-size: 11px; color: var(--mute); min-width: 1.4rem; flex: none; }
.qs { display: flex; gap: .8rem; align-items: baseline; margin: 1.1rem 0 .4rem; padding-top: .9rem; border-top: 1px solid var(--line); }
.qs .src { font-family: 'Inter', 'Noto Sans JP', serif; font-size: 1.35rem; line-height: 1.5; }
.qs .tpl { font-size: 1rem; color: var(--ink-2); margin-top: .3rem; line-height: 2; }
.bl { display: inline-block; min-width: 2.2em; padding: 0 .4em; margin: 0 .15em; border-bottom: 2px solid var(--ink); font-family: var(--mono); font-size: 11px; line-height: 1.5; text-align: center; color: var(--ink); }
.bln { display: flex; gap: .7rem; align-items: baseline; padding: .45rem 0 0 2.2rem; }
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
.lg { display: grid; grid-template-columns: 150px 92px 120px 1fr; gap: 1rem; align-items: baseline; padding: .65rem 0; border-bottom: 1px solid var(--line); font-size: .9rem; }
.lg .nm { color: var(--ink); font-weight: 500; }
.lg .stg { font-size: .84rem; color: var(--ink); }
.lg .dt { font-size: .82rem; color: var(--ink-2); }
.lg .dt span { display: block; font-size: .76rem; color: var(--mute); margin-top: .1rem; }
.lg .gauge { align-self: start; margin-top: .5rem; }
.gauge { display: flex; gap: 3px; }
.gauge s { position: relative; flex: 1; height: 5px; background: var(--line); text-decoration: none; }
.gauge s i { position: absolute; left: 0; top: 0; bottom: 0; background: var(--ink); }
.st-key-home_world_map { margin-top: .4rem; }
.st-key-wide { margin-left: auto; }
.st-key-wide p { font-family: var(--mono); font-size: 11px; letter-spacing: .1em; color: var(--mute); }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


def label(text: str, where=st) -> None:
    where.markdown(f'<div class="label">{html.escape(text)}</div>', unsafe_allow_html=True)


def step_header(num: str, title: str, sub: str) -> None:
    st.markdown(
        f'<div class="step"><span class="num">{num}</span><span class="ttl">{html.escape(title)}</span>'
        f'<span class="sub">{html.escape(sub)}</span></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
try:
    settings: Settings = load_settings()
except ConfigError as e:
    st.error(f"settings.yaml を読み込めません: {e}")
    st.stop()

languages, lang_errors = list_languages()
if not languages:
    st.error("configs/languages/ に有効な言語設定がありません。\n\n" + "\n".join(lang_errors))
    st.stop()

try:
    registry = load_registry()
    profile = load_profile()
except ConfigError as e:
    st.error(f"言語の登録簿 / 学習者プロフィールを読み込めません: {e}")
    st.stop()

ss = st.session_state
ss.setdefault("source_text", "")
ss.setdefault("analysis", None)  # dict: id, result, lang, source, title, mode
ss.setdefault("save_results", None)
ss.setdefault("fetched_models", {})
ss.setdefault("flash", None)
ss.setdefault("vocab_ver", 0)


def _dir_stamp(vault_root: str, lang_key: str) -> tuple:
    try:
        v = resolve_vault(vault_root)
    except VaultError:
        return ()
    out = []
    for sub in (words_subdir(settings, lang_key), tests_subdir(settings, lang_key)):
        d = v / sub
        out.append(d.stat().st_mtime_ns if d.is_dir() else 0)
    return tuple(out)


@st.cache_data(show_spinner=False, max_entries=32)
def _vocab_state(vault_root: str, lang_key: str, ver: int, stamp: tuple):
    return scan_words(vault_root, settings, languages[lang_key]), list_quizzes(vault_root, settings, lang_key)


def vocab_state(vault_root: str, lang_key: str):
    """(単語ノートの索引, 確認テストの一覧)。Vault の書き込み後は refresh_vocab() で読み直す。"""
    return _vocab_state(vault_root, lang_key, ss.vocab_ver, _dir_stamp(vault_root, lang_key))


def refresh_vocab() -> None:
    ss.vocab_ver += 1


def _short(k: str) -> str:
    i = registry.info(k)
    return i.label[:-1] if i.label.endswith("訳") and len(i.label) == 2 else i.name


def dir_labels(lang_key: str) -> dict[str, str]:
    """確認テストの方向の表示名（例: 羅→和 / 和→羅）。"""
    a, b = _short(lang_key), _short(profile.primary)
    return {"to_primary": f"{a}→{b}", "to_target": f"{b}→{a}"}


primary_name = registry.info(profile.primary).name

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown('<div class="brand">BABEL<br>DISTILLERY</div>', unsafe_allow_html=True)

    label("Language", st.sidebar)
    lang_keys = list(languages)
    default_lang = settings.default_language if settings.default_language in languages else lang_keys[0]
    lang_key = st.selectbox(
        "対象言語", lang_keys, index=lang_keys.index(default_lang),
        format_func=lambda k: languages[k].display_name, label_visibility="collapsed",
    )
    lang: LanguageConfig = languages[lang_key]

    # --- 学習者: 主訳と副訳
    label("Learner — 主訳 " + registry.info(profile.primary).name, st.sidebar)
    ranked = {k.language: (score, src) for k, score, src in rank_known(profile, registry, lang_key)}
    sub_options = list(ranked) + sorted(
        (k for k in registry.languages if k not in ranked and k not in (lang_key, profile.primary)),
        key=lambda k: -registry.similarity(lang_key, k)[0],
    )

    def _sub_fmt(k: str) -> str:
        score, src = ranked.get(k) or registry.similarity(lang_key, k)
        known = "" if k in ranked else " · 未登録"
        return f"{registry.info(k).name}  {score:.2f}（{src}）{known}"

    sub_keys = st.multiselect(
        "副訳", sub_options, default=default_subs(profile, registry, lang_key), format_func=_sub_fmt,
        key=f"subs_{lang_key}", placeholder="副訳なし", label_visibility="collapsed",
        help="読める言語を、解析する言語に近い順に並べています（数値は類似度。語彙＝Ethnologue の語彙類似度、系統＝系統分類の近さ）",
    )
    with st.expander("学習者プロフィール"):
        prof_df = pd.DataFrame([{"language": k.language, "level": k.level, "stage": k.stage} for k in profile.known],
                               columns=["language", "level", "stage"])
        prof_df["stage"] = prof_df["stage"].astype("Int64")
        prof_edit = st.data_editor(
            prof_df, num_rows="dynamic", hide_index=True, width="stretch", key="profile_editor",
            column_config={
                # サイドバーは狭いので列幅を詰める（サイドバーの端を少し広げれば全体が収まる）
                "language": st.column_config.SelectboxColumn(
                    "読める言語", options=[k for k in registry.languages if k != profile.primary],
                    format_func=lambda k: registry.info(k).name, required=True, width=96),
                "level": st.column_config.TextColumn("レベル", help="副訳の難しさの目安（例: TOEIC 700 程度）",
                                                     width=120),
                "stage": st.column_config.NumberColumn(
                    "段階", min_value=0, max_value=5, step=1, format="%d", width=56,
                    help="自己申告の段階（0〜5）。ホーム画面の地図で、確認テストの結果がたまるまでの到達度の目安になる。"
                         "コア語彙の 1/16・1/8・1/4・1/2・全部を知っていれば段階 1〜5（英語で TOEIC 700 程度なら 4 前後）"),
            },
        )
        st.caption("表が切れるときは、サイドバーの右端をドラッグして広げてください。")
        max_subs = st.number_input("副訳の最大数", 0, 5, profile.max_subs)
        if st.button("プロフィールを保存", width="stretch"):
            profile.known = [
                KnownLanguage(language=str(r["language"]), level="" if pd.isna(r.get("level")) else str(r["level"]),
                              stage=None if pd.isna(r.get("stage")) else max(0, min(5, int(r["stage"]))))
                for r in prof_edit.to_dict("records") if isinstance(r.get("language"), str) and r["language"]
            ]
            profile.max_subs = int(max_subs)
            save_profile(profile)
            for k in [k for k in ss if str(k).startswith("subs_")]:
                del ss[k]  # 副訳の初期選択をプロフィールに合わせ直す
            st.rerun()

    label("Vault", st.sidebar)
    vault_root = st.text_input("Obsidian Vault のパス", value=settings.vault_root, key="vault_root",
                               placeholder="C:/Users/you/Documents/Vault", label_visibility="collapsed")
    try:
        _vp = resolve_vault(vault_root)
        st.markdown(f'<div class="state ok">{html.escape(str(_vp.name))}</div>', unsafe_allow_html=True)
        vault_ok = True
    except VaultError as e:
        st.markdown(f'<div class="state ng">{html.escape(str(e))}</div>', unsafe_allow_html=True)
        vault_ok = False
    legacy = [it for it in find_legacy_notes(vault_root, settings) if it.action != "skip"] if vault_ok else []
    if legacy:
        st.markdown(f'<div class="state ng">旧構造のノート {len(legacy)} 件（言語別フォルダ化の前の形式）</div>',
                    unsafe_allow_html=True)
        if st.button("新しい構造へ移行", width="stretch",
                     help="10_Texts・30_Grammar のノートを言語別フォルダへ移動し、語根ノートの language: を languages: に変換します"):
            done = migrate_legacy(legacy)
            bad = [f"{it.rel_src}: {msg}" for it, ok, msg in done if not ok]
            ss.flash = ("warning", "一部移行できませんでした:\n" + "\n".join(bad)) if bad else \
                ("success", f"{len(done)} 件を移行しました。")
            st.rerun()

    # --- 新出単語と確認テストの進み具合
    size = settings.quiz_batch_size
    if vault_ok:
        w_index, w_quizzes = vocab_state(vault_root, lang_key)
        w_pending = untested(w_index, tested_keys(w_quizzes))
        n_learning = sum(1 for w in w_index.values() if w.status == "learning")
        untaken = sum(1 for q in w_quizzes for d in DIRECTIONS if q.part(d) and not q.last_attempt(d))
        due = len(w_pending) // size
        fill = 100 if due else len(w_pending) % size / size * 100
        extra = []
        if due:
            extra.append(f"<b>テスト作成待ち {due} 回分</b>")
        if untaken:
            extra.append(f"<b>未受験 {untaken}</b>")
        label("Words — " + words_subdir(settings, lang_key), st.sidebar)
        st.markdown(
            f'<div class="meter"><div class="bar"><span style="width:{fill:.0f}%"></span></div>'
            f'<div class="mt">次のテストまで {min(len(w_pending), size)} / {size} 語<br>'
            f'学習中 {n_learning} · 既知 {len(w_index) - n_learning} · テスト {len(w_quizzes)}'
            + ("<br>" + " · ".join(extra) if extra else "") + "</div></div>",
            unsafe_allow_html=True,
        )
    else:
        w_index, w_quizzes, w_pending = {}, [], []

    label("Note — " + texts_subdir(settings, lang_key), st.sidebar)
    existing_notes = list_text_notes(vault_root, settings, lang_key) if vault_ok else []
    note_mode = st.radio("出力先", ["新規作成", "既存に追記"], horizontal=True, label_visibility="collapsed")
    if note_mode == "既存に追記":
        if existing_notes:
            title = st.selectbox("既存ノート", existing_notes, label_visibility="collapsed")
        else:
            st.markdown('<div class="state ng">既存のテキストノートがありません</div>', unsafe_allow_html=True)
            title = ""
    else:
        title = st.text_input("ノート名", placeholder="例: Carmina Burana — O Fortuna", label_visibility="collapsed")
        if title.strip():
            safe = sanitize_filename(title)
            if safe in existing_notes:
                st.markdown('<div class="state ok">既存ノートに追記されます</div>', unsafe_allow_html=True)
            elif safe != title.strip():
                st.markdown(f'<div class="state ng">保存名: {html.escape(safe)}</div>', unsafe_allow_html=True)

    label("Model", st.sidebar)
    prov_keys = list(settings.providers)
    prov_key = st.selectbox(
        "プロバイダ", prov_keys, index=prov_keys.index(settings.default_provider),
        format_func=lambda k: settings.providers[k].label, label_visibility="collapsed",
    )
    prov = settings.providers[prov_key]
    is_default_prov = prov_key == settings.default_provider
    is_claude = prov.kind == "anthropic"
    base_url = st.text_input(
        "Base URL", value=(settings.env_base_url if is_default_prov and settings.env_base_url else prov.base_url),
        key=f"base_url_{prov_key}", placeholder="既定（https://api.anthropic.com）" if is_claude else "",
    )
    api_key = st.text_input("API Key", value=prov.resolve_api_key(), type="password", key=f"api_key_{prov_key}",
                            help=f"未入力時は環境変数 {prov.api_key_env} を使用")
    model_opts = list(dict.fromkeys(
        ([settings.env_model] if is_default_prov and settings.env_model else [])
        + [prov.default_model] + prov.models + ss.fetched_models.get(prov_key, [])
    ))
    model_opts = [m for m in model_opts if m]
    model = st.selectbox("Model", model_opts, index=0, key=f"model_{prov_key}", accept_new_options=True,
                         help="一覧にないモデル名は直接入力できます")

    with st.expander("詳細設定"):
        temperature, effort = float(settings.temperature), settings.effort
        if is_claude:
            levels = ["low", "medium", "high", "xhigh", "max"]
            effort = st.select_slider(
                "Effort", levels, value=effort if effort in levels else "high",
                help="推論の深さ。高いほど精密だが時間と費用が増える（文献学的な解析は high 以上を推奨）",
            )
        else:
            temperature = st.slider("Temperature", 0.0, 1.0, temperature, 0.05)
        timeout = st.number_input("Timeout (秒)", 10, 900, int(settings.timeout_seconds), 10)

    llm_settings = LLMSettings(
        base_url=base_url.strip(), api_key=api_key.strip(), model=(model or "").strip(),
        temperature=temperature, timeout=float(timeout), max_retries=settings.max_retries,
        kind=prov.kind, effort=effort,
    )
    if st.button("接続テスト", width="stretch"):
        try:
            with st.spinner("接続中…"):
                ids = list_models(llm_settings)
            ss.fetched_models[prov_key] = ids[:50]
            st.markdown(f'<div class="state ok">接続OK — {len(ids)} models</div>', unsafe_allow_html=True)
        except LLMError as e:
            st.markdown(f'<div class="state ng">{html.escape(str(e))}</div>', unsafe_allow_html=True)

    for w in settings.warnings + lang_errors:
        st.caption(w)

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
analysis = ss.analysis
saved = ss.save_results is not None and analysis is not None and ss.save_results.get("id") == analysis["id"]
stage = 3 if saved else (2 if analysis else 1)

# 「全幅」: 解析・確認テストで本文の最大幅（1120px）を外し、表をウインドウの横幅いっぱいに広げる。
# オフにしたことは URL（?wide=0）に残すので、再読み込みしても戻らない
if "wide" not in ss:
    ss.wide = st.query_params.get("wide") != "0"


def _remember_wide() -> None:
    if ss.wide:
        st.query_params.pop("wide", None)
    else:
        st.query_params["wide"] = "0"


if ss.get("app_mode", "home") == "home":
    # ホームは地図を画面いっぱいに広げる（見出しを省き、本文の最大幅を外す）
    st.markdown(
        "<style>.block-container { max-width: none; padding-top: 2.6rem; padding-left: 1.5rem;"
        " padding-right: 1.5rem; }</style>",
        unsafe_allow_html=True,
    )
else:
    if ss.wide:
        st.markdown(
            "<style>.block-container { max-width: none; padding-left: 2.2rem; padding-right: 2.2rem; }</style>",
            unsafe_allow_html=True,
        )
    st.markdown(
        '<div class="eyebrow">Babel-Distillery</div>'
        '<div class="hero">原文を<b>蒸留</b>し、Vault で<b>熟成</b>させる。</div>'
        f'<div class="lede">{html.escape(lang.display_name)} — 翻訳・品詞分解・語根・構文を Obsidian へ。'
        f'新出単語は {settings.quiz_batch_size} 語ごとに確認テストへ。</div>',
        unsafe_allow_html=True,
    )
c_mode, c_wide = st.columns([4, 1], vertical_alignment="center")
with c_mode:
    app_mode = st.segmented_control(
        "モード", ["home", "analyze", "quiz"], default="home", required=True, key="app_mode",
        format_func={"home": "ホーム", "analyze": "解析", "quiz": "確認テスト"}.get, label_visibility="collapsed",
    )
if app_mode != "home":
    c_wide.toggle("全幅", key="wide", on_change=_remember_wide,
                  help="本文と表をウインドウの横幅いっぱいに広げます。オフにすると読みやすい幅（1120px）に戻ります")
if app_mode == "home":
    if ss.flash:
        kind, msg = ss.flash
        getattr(st, kind)(msg)
        ss.flash = None
    home_page.render(
        settings=settings, registry=registry, profile=profile, languages=languages,
        vault_root=vault_root, vault_ok=vault_ok, vocab_state=vocab_state,
    )
    st.stop()
if app_mode == "quiz":
    if ss.flash:
        kind, msg = ss.flash
        getattr(st, kind)(msg)
        ss.flash = None
    quiz_page.render(
        settings=settings, lang=lang, vault_root=vault_root, vault_ok=vault_ok, llm=llm_settings,
        labels=dir_labels(lang_key), primary_name=primary_name, index=w_index, quizzes=w_quizzes,
        pending=w_pending, refresh=refresh_vocab,
    )
    st.stop()

cls = lambda i: "done" if i < stage else ("on" if i == stage else "")  # noqa: E731
st.markdown(
    f'<div class="progress"><div class="{cls(1)}">01 Input</div><div class="{cls(2)}">02 Review</div>'
    f'<div class="{cls(3)}">03 Stack</div></div>',
    unsafe_allow_html=True,
)

if ss.flash:
    kind, msg = ss.flash
    getattr(st, kind)(msg)
    ss.flash = None

# ---------------------------------------------------------------------------
# Step 01 — Input
# ---------------------------------------------------------------------------
step_header("01", "入力", "原文をペーストして解析")


def _paste_clipboard() -> None:
    try:
        import pyperclip

        text = pyperclip.paste()
    except Exception as e:  # noqa: BLE001
        ss.flash = ("warning", f"クリップボードを読み取れませんでした（{type(e).__name__}）。Ctrl+V で貼り付けてください。")
        return
    if text and text.strip():
        ss.source_text = text
    else:
        ss.flash = ("info", "クリップボードが空です。")


def _clear() -> None:
    ss.source_text = ""


st.text_area("原文", key="source_text", height=190, label_visibility="collapsed",
             placeholder="Prata iam rident, iam vento ...")

n_chars = len(ss.source_text)
c1, c2, c3, c4 = st.columns([1, 1, 3.6, 1.6])
c1.button("貼り付け", help="クリップボードの内容を原文欄に貼り付けます", on_click=_paste_clipboard, width="stretch")
c2.button("クリア", on_click=_clear, width="stretch")
c3.markdown(
    f'<div class="meta" style="padding-top:.6rem">{n_chars:,} / {settings.max_input_chars:,} chars'
    f' · {html.escape(prov.label)} · {html.escape(llm_settings.model or "-")}</div>',
    unsafe_allow_html=True,
)
run = c4.button("解析を実行", type="primary", width="stretch", disabled=not ss.source_text.strip())

if run:
    src = ss.source_text.strip()
    if len(src) > settings.max_input_chars:
        st.error(f"原文が長すぎます（{len(src):,} 文字）。{settings.max_input_chars:,} 文字以内に区切って解析してください。")
    else:
        try:
            with st.spinner(f"{llm_settings.model} で解析中…"):
                subs = [registry.sublang(k, profile.level_of(k)) for k in sub_keys]
                level = profile.level_of(lang_key)
                result, mode = analyze(src, lang, llm_settings, title=title.strip(), subs=subs, learner_level=level)
            # 新出単語の初期判定（解析した時点の Vault を基準に固定する）
            new0 = initial_flags(result, lang, w_index, level)
            ss.analysis = {"id": uuid.uuid4().hex[:8], "result": result, "lang": lang_key,
                           "source": src, "title": title.strip(), "mode": mode, "subs": list(sub_keys),
                           "new0": new0, "level": level}
            ss.save_results = None
            st.rerun()
        except LLMError as e:
            st.error(str(e))

# ---------------------------------------------------------------------------
# Step 02 — Review
# ---------------------------------------------------------------------------
step_header("02", "確認・微調整", "セルを直接編集できます")

if not analysis:
    st.markdown('<div class="empty">解析結果がここに表示されます。</div>', unsafe_allow_html=True)
    st.stop()

aid = analysis["id"]
res: AnalysisResult = analysis["result"]
a_lang: LanguageConfig = languages.get(analysis["lang"], lang)
if analysis["lang"] != lang_key:
    st.caption(f"この解析結果は {a_lang.display_name} の設定で作成されています。")
st.markdown(f'<div class="meta">output mode: {analysis["mode"]} · {len(res.tokens)} tokens · '
            f'{len(res.roots)} roots · {len(res.grammar_points)} grammar</div>', unsafe_allow_html=True)


def _status_tag(exists: bool | None) -> str:
    if exists is None:
        return '<span class="tag dim">—</span>'
    return '<span class="tag">Append</span>' if exists else '<span class="tag solid">New</span>'


# --- translation（原文と訳の行間表示。描画は分解テーブルの編集内容を反映するため後で行う）
label("Translation — 原文と訳")
layers = st.pills(
    "表示", list(LAYERS), selection_mode="multi", default=DEFAULT_LAYERS, format_func=LAYERS.get,
    key=f"layers_{aid}", label_visibility="collapsed",
)
interlinear_slot = st.container()
a_subs: list[str] = analysis.get("subs") or [t.language for t in res.sub_translations]
sub_labels = {k: registry.info(k).label for k in a_subs}
with st.expander("訳文を編集"):
    translation = st.text_area(f"訳（{registry.info(profile.primary).name}）", value=res.translation,
                               key=f"tr_{aid}", height=110)
    sub_texts = {
        k: st.text_area(f"{sub_labels[k]}（{registry.info(k).name}）", value=res.sub_text(k),
                        key=f"tr_{aid}_{k}", height=90)
        for k in a_subs
    }

# --- tokens
label("Breakdown — 品詞分解")
col_keys = [c.key for c in a_lang.table_columns]
new0: list[bool] = list(analysis.get("new0") or [])
new0 += [False] * (len(res.tokens) - len(new0))
tok_df = pd.DataFrame(
    [{"new": bool(new0[i]), **{k: t.cells.get(k, "") for k in col_keys}, "roots": ", ".join(t.roots)}
     for i, t in enumerate(res.tokens)],
    columns=["new"] + col_keys + ["roots"],
)
tok_cfg = {c.key: st.column_config.TextColumn(c.label, help=c.description) for c in a_lang.table_columns}
tok_cfg["new"] = st.column_config.CheckboxColumn(
    "新出", width="small", default=False,
    help="Vault の単語ノートにまだない語。保存すると新出単語として登録し、確認テストに出します。"
         "知っている語はチェックを外すと「既知の語」として登録され、次からは新出になりません。",
)
tok_cfg["roots"] = st.column_config.TextColumn("語根", help="カンマ区切り。下の語根リストの名前と一致させてください")
tok_edit = st.data_editor(tok_df, column_config=tok_cfg, num_rows="dynamic", width="stretch",
                          hide_index=True, key=f"tok_{aid}")
new_meta = st.empty()

# --- roots
# 列数が多いので Roots / Grammar は全幅で縦に並べる
cl, cr = st.container(), st.container()
with cl:
    label("Roots — " + settings.roots_dir)
    root_df = pd.DataFrame(
        [{"root": r.root, "meaning": r.meaning, "cognates": " / ".join(r.cognates), "origin": r.origin,
          "derived_words": ", ".join(r.derived_words)}
         for r in res.roots],
        columns=["root", "meaning", "cognates", "origin", "derived_words"],
    )
    root_edit = st.data_editor(
        root_df, num_rows="dynamic", width="stretch", hide_index=True, key=f"root_{aid}",
        column_config={
            "root": st.column_config.TextColumn("語根", required=True),
            "meaning": st.column_config.TextColumn("意味"),
            "cognates": st.column_config.TextColumn(
                a_lang.root_cognates.label, width="large",
                help="「 / 」区切り（例: ventilate（換気する） / event（出来事））",
            ),
            "origin": st.column_config.TextColumn("語源"),
            "derived_words": st.column_config.TextColumn("派生語"),
        },
    )
with cr:
    label("Grammar — " + settings.grammar_dir)
    gr_df = pd.DataFrame(
        [{"topic": g.topic, "explanation": g.explanation, "example": g.example} for g in res.grammar_points],
        columns=["topic", "explanation", "example"],
    )
    gr_edit = st.data_editor(
        gr_df, num_rows="dynamic", width="stretch", hide_index=True, key=f"gr_{aid}",
        column_config={
            "topic": st.column_config.TextColumn("構文パターン", required=True),
            "explanation": st.column_config.TextColumn("解説"),
            "example": st.column_config.TextColumn("用例"),
        },
    )


def _split_csv(v) -> list[str]:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return []
    return [x.strip() for x in str(v).replace("、", ",").split(",") if x.strip()]


def _s(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def _truthy(v) -> bool:
    try:
        return bool(v) and not pd.isna(v)
    except (TypeError, ValueError):
        return False


edited = normalize(
    {
        "translation": translation,
        "sub_translations": [{"language": k, "text": v} for k, v in sub_texts.items()],
        "tokens": [
            {**{k: _s(row.get(k)) for k in col_keys}, "roots": _split_csv(row.get("roots")),
             "new": _truthy(row.get("new"))}
            for row in tok_edit.to_dict("records")
            if any(_s(row.get(k)).strip() for k in col_keys)
        ],
        "roots": [
            {"root": _s(r.get("root")), "meaning": _s(r.get("meaning")), "origin": _s(r.get("origin")),
             "derived_words": _split_csv(r.get("derived_words")),
             "cognates": [x.strip() for x in _s(r.get("cognates")).replace("\n", "/").split("/") if x.strip()]}
            for r in root_edit.to_dict("records")
        ],
        "grammar_points": [
            {"topic": _s(g.get("topic")), "explanation": _s(g.get("explanation")), "example": _s(g.get("example"))}
            for g in gr_edit.to_dict("records")
        ],
    },
    a_lang,
)

# --- 新出単語: 単語ノートに反映する語と、テキストノートの辞書形リンク
a_index, a_quizzes = vocab_state(vault_root, a_lang.language_name) if vault_ok else ({}, [])
new_flags = [t.new for t in edited.tokens]
entries = collect_entries(edited, a_lang, new_flags, new0, a_index, original=res,
                          source_text=analysis["source"], start_no=next_no(a_index))
wlinks = word_links(entries, settings, a_lang.language_name)
n_new = sum(1 for e in entries if e.action == "new")
n_known = sum(1 for e in entries if e.action == "known")
after = len(untested(a_index, tested_keys(a_quizzes))) + n_new
size = settings.quiz_batch_size
if saved:  # 保存後は登録済みの語が「既出」になるので、登録した結果を示す
    _wc = [c for c, _, ok in ss.save_results["results"] if ok and c.kind == "word" and c.status == "create"]
    new_meta.markdown(
        f'<div class="meta">保存済み · 新出単語 {sum(1 for c in _wc if "新出" in "".join(c.notes))} 語を登録'
        f' · 未テスト {len(untested(a_index, tested_keys(a_quizzes)))} 語</div>',
        unsafe_allow_html=True,
    )
else:
    new_meta.markdown(
        f'<div class="meta">新出 {n_new} 語（行間訳の ● 印）'
        + (f' · 既知として登録 {n_known} 語' if n_known else "")
        + f' · 保存後の未テスト {after} 語'
        + (f' → 確認テスト {after // size} 回分を作成' if after >= size else f'（あと {size - after} 語で確認テスト）')
        + "</div>",
        unsafe_allow_html=True,
    )

with interlinear_slot:
    st.html(render_interlinear(
        res, a_lang, analysis["source"], layers=layers, uid=aid,
        cells_override=[t.cells for t in edited.tokens],
        primary_code=registry.info(profile.primary).code,
        sub_codes={k: registry.info(k).code for k in a_subs},
        new_flags=new_flags,
    ))
    if translation.strip() != res.translation.strip() or any(
        v.strip() != res.sub_text(k).strip() for k, v in sub_texts.items()
    ):
        st.caption("訳文を編集済みです。上の対応表示は解析時の訳にもとづいています。")

with cl:
    if edited.roots:
        chips = "".join(
            f'<span>{_status_tag(note_exists(vault_root, settings.roots_dir, r.root))} {html.escape(r.root)}</span>'
            for r in edited.roots
        )
        st.markdown(f'<div class="chips">{chips}</div>', unsafe_allow_html=True)
with cr:
    if edited.grammar_points:
        chips = "".join(
            f'<span>{_status_tag(note_exists(vault_root, grammar_subdir(settings, a_lang.language_name), g.topic))} {html.escape(g.topic)}</span>'
            for g in edited.grammar_points
        )
        st.markdown(f'<div class="chips">{chips}</div>', unsafe_allow_html=True)

label("Preview — " + settings.texts_dir)
section_md = render_text_section("N", analysis["source"], edited, a_lang, settings, sub_labels, wlinks)
t1, t2 = st.tabs(["Rendered", "Markdown"])
with t1:
    # Obsidian と同じく引用内の改行を保持して表示
    with st.container(key="preview"):
        st.markdown(re.sub(r"(?m)^(>.*)$", lambda m: m.group(1) + "  ", section_md))
with t2:
    st.code(section_md, language="markdown")

# ---------------------------------------------------------------------------
# Step 03 — Stack
# ---------------------------------------------------------------------------
step_header("03", "Obsidian へスタック", "10_Texts · 20_Roots · 30_Grammar · 40_Words へ一括書き込み")

save_title = title.strip() or analysis["title"]
STATUS_LABEL = {"create": ("New", "solid"), "update": ("Append", ""), "unchanged": ("Same", "dim"),
                "skip": ("Skip", "dim"), "error": ("Error", "")}


def _row_html(c, msg: str) -> str:
    name, k = STATUS_LABEL[c.status]
    if msg and msg not in ("作成", "追記", "変更なし"):
        name, k = "Failed", ""
    add, rem = c.line_stats() if c.will_write else (0, 0)
    stat = f"+{add} −{rem}" if c.will_write else ""
    notes = " / ".join(c.notes + ([msg] if msg and msg not in ("作成", "追記", "変更なし") else []))
    return (
        f'<div class="row"><span class="tag {k}">{name}</span>'
        f'<span><span class="path">{html.escape(c.rel_path)}</span>'
        f'<span class="note">{html.escape(notes)}</span></span><span class="stat">{stat}</span></div>'
    )


def render_rows(items) -> None:
    """変更の一覧。単語ノートは件数が多くなるので 1 行にまとめ、内訳は折りたたむ。"""
    words = [(c, m) for c, m in items if c.kind == "word"]
    rows = [_row_html(c, m) for c, m in items if c.kind != "word"]
    if words:
        made = sum(1 for c, _ in words if c.status == "create" and "新出" in "".join(c.notes))
        known = sum(1 for c, _ in words if c.status == "create" and "既知" in "".join(c.notes))
        upd = sum(1 for c, _ in words if c.status == "update")
        parts = [f"新出 {made}"] + ([f"既知 {known}"] if known else []) + ([f"出現の追記 {upd}"] if upd else [])
        rows.append(
            f'<div class="row"><span class="tag solid">Words</span>'
            f'<span><span class="path">{html.escape(words[0][0].rel_path.rsplit("/", 1)[0])}/</span>'
            f'<span class="note">{" · ".join(parts)}</span></span><span class="stat">{len(words)} files</span></div>'
        )
    st.markdown(f'<div class="rows">{"".join(rows)}</div>', unsafe_allow_html=True)
    if words:
        with st.expander(f"単語ノート {len(words)} 件の内訳"):
            st.markdown(f'<div class="rows">{"".join(_row_html(c, m) for c, m in words)}</div>',
                        unsafe_allow_html=True)


def render_diffs(changes) -> None:
    for c in changes:
        if c.will_write:
            with st.expander(c.rel_path):
                st.code(c.diff() or "(no diff)", language="diff")


stack_opts = {"lang_code": registry.info(a_lang.language_name).code, "sub_labels": sub_labels}
cA, cB = st.columns([3, 1.6])
with cA:
    allow_dup = st.checkbox("同じ原文がノートにあっても追記する", value=False)
    st.markdown(f'<div class="meta">→ {html.escape(texts_subdir(settings, a_lang.language_name))}/'
                f'{html.escape(sanitize_filename(save_title) if save_title else "（ノート名未指定）")}.md</div>',
                unsafe_allow_html=True)
with cB:
    do_save = st.button("Obsidian に保存・追記", type="primary", width="stretch",
                        disabled=not (vault_ok and save_title))

if not vault_ok:
    st.caption("サイドバーで Obsidian Vault のパスを設定してください。")
elif not save_title:
    st.caption("サイドバーで出力先のテキストノート名を指定してください。")

if do_save:
    try:
        plan = plan_stack(vault_root, settings, a_lang, save_title, analysis["source"], edited,
                          allow_duplicate=allow_dup, words=entries, **stack_opts)
        results = apply_plan(plan)
        ss.save_results = {"id": aid, "plan": plan, "results": [(r.change, r.message, r.ok) for r in results]}
        refresh_vocab()
        # 新出単語がたまっていれば確認テストを作る
        if any(r.ok and r.change.kind == "word" and r.change.will_write for r in results):
            try:
                with st.spinner(f"新出単語が {settings.quiz_batch_size} 語たまったので確認テストを作成中…"):
                    made = create_due_quizzes(vault_root, settings, a_lang, primary=primary_name,
                                              labels=dir_labels(a_lang.language_name), s=llm_settings)
                if made:
                    ss.flash = ("success", f"{'・'.join(q.id for q in made)} を作成しました。"
                                           "上の「確認テスト」から受けられます。")
            except (LLMError, VaultError) as e:
                ss.flash = ("warning", f"保存は完了しました。確認テストは作成できませんでした（{e}）。"
                                       "「確認テスト」画面から作り直せます。")
            refresh_vocab()
        st.rerun()
    except VaultError as e:
        st.error(str(e))

if saved:
    data = ss.save_results
    ok = sum(1 for c, _, good in data["results"] if good and c.will_write)
    fail = sum(1 for _, _, good in data["results"] if not good)
    label(f"Result — {ok} files written" + (f" · {fail} failed" if fail else ""))
    for w in data["plan"].warnings:
        st.caption(w)
    render_rows([(c, m) for c, m, _ in data["results"]])
    label("Diff")
    render_diffs([c for c, _, good in data["results"] if good])
elif vault_ok and save_title:
    with st.expander("書き込み予定の差分を確認（ドライラン）"):
        try:
            plan = plan_stack(vault_root, settings, a_lang, save_title, analysis["source"], edited,
                              allow_duplicate=allow_dup, words=entries, **stack_opts)
            for w in plan.warnings:
                st.caption(w)
            render_rows([(c, "") for c in plan.changes])
            render_diffs(plan.changes)
        except VaultError as e:
            st.caption(str(e))

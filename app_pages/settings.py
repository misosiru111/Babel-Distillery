"""設定: 言語（表示・母語・学ぶ言語・読める言語）、解析に使う AI、学習データ。"""

from __future__ import annotations

import os
import sqlite3

import pandas as pd
import streamlit as st

from core import i18n
from core import speech as ai_speech
from core.config_loader import ConfigError, save_env_var
from core.i18n import t
from core.languages import support
from core.learner import KnownLanguage, SpeechPrefs, save_profile
from core.llm_analyzer import LLMBusyError, LLMError, LLMSettings, chat_models, list_models, ping
from core.store import PROJECT_DIR, StoreError, db_file
from core.vault_import import VaultImportError, import_vault
from ui import context

ctx = context.get()
ss = st.session_state
profile, registry, settings, store = ctx.profile, ctx.registry, ctx.settings, ctx.store
all_langs = list(registry.languages)


def mark(key: str) -> str:
    s = support(key)
    return " ★" if s["grammar"] or s["core"] else ""


tab_lang, tab_ai, tab_data = st.tabs([f":material/translate: {t('set.tab_lang')}", f":material/key: {t('set.tab_ai')}",
                                      f":material/database: {t('set.tab_data')}"])

# ---------------------------------------------------------------------------
# 言語
# ---------------------------------------------------------------------------
with tab_lang:
    with st.form("set_lang", border=False):
        ui = st.segmented_control(t("set.ui"), list(i18n.UI_LANGUAGES), default=i18n.language(), required=True,
                                  format_func=i18n.UI_LANGUAGES.get)
        primary = st.selectbox(t("set.native"), all_langs, index=all_langs.index(profile.primary)
                               if profile.primary in all_langs else 0,
                               format_func=lambda k: registry.info(k).choice, help=t("set.native_help"))
        learning = st.multiselect(t("set.learning"), all_langs, default=[k for k in ctx.languages if k in all_langs],
                                  format_func=lambda k: registry.info(k).choice + mark(k), help=t("set.learning_help"),
                                  placeholder=t("set.learning_ph"))
        st.caption(t("set.star"))
        prof_df = pd.DataFrame([{"language": k.language, "level": k.level, "stage": k.stage} for k in profile.known],
                               columns=["language", "level", "stage"])
        prof_df["stage"] = prof_df["stage"].astype("Int64")
        known = st.data_editor(
            prof_df, num_rows="dynamic", hide_index=True, width="stretch", key="set_known", alt=t("set.alt_known"),
            column_config={
                "language": st.column_config.SelectboxColumn(t("set.known"), options=all_langs, required=True,
                                                             format_func=lambda k: registry.info(k).name),
                "level": st.column_config.TextColumn(t("set.level"), help=t("set.level_help")),
                "stage": st.column_config.NumberColumn(t("set.stage"), min_value=0, max_value=5, step=1, format="%d",
                                                       help=t("set.stage_help")),
            },
        )
        max_subs = st.number_input(t("set.max_subs"), 0, 5, profile.max_subs, help=t("set.max_subs_help"))
        if st.form_submit_button(t("common.save"), type="primary", icon=":material/save:"):
            profile.ui = ui or i18n.language()
            profile.primary = primary
            profile.learning = [k for k in learning if k != primary]
            profile.known = [
                KnownLanguage(language=str(r["language"]), level="" if pd.isna(r.get("level")) else str(r["level"]),
                              stage=None if pd.isna(r.get("stage")) else max(0, min(5, int(r["stage"]))))
                for r in known.to_dict("records") if isinstance(r.get("language"), str) and r["language"]
                and r["language"] != primary
            ]
            profile.max_subs = int(max_subs)
            save_profile(profile)
            for k in [k for k in ss if str(k).startswith("subs_")]:
                del ss[k]  # 副訳の初期選択をプロフィールに合わせ直す
            i18n.set_language(profile.ui)
            context.flash("success", t("set.saved"))
            st.rerun()

# ---------------------------------------------------------------------------
# AI
# ---------------------------------------------------------------------------
with tab_ai:
    prov_keys = list(settings.providers)
    prov_key = st.selectbox(t("set.provider"), prov_keys, index=prov_keys.index(ctx.provider_key),
                            format_func=lambda k: settings.providers[k].label, key="set_provider")
    prov = settings.providers[prov_key]
    same = prov_key == ctx.provider_key
    cur = ctx.llm()
    is_claude = prov.kind == "anthropic"
    has_key = bool(os.getenv(prov.api_key_env))
    api_key = st.text_input(
        t("set.api_key"), type="password", key=f"set_key_{prov_key}",
        placeholder=t("set.key_saved") if has_key else (t("set.key_optional") if prov.fallback_api_key else "sk-…"),
        help=t("set.api_key_help", env=prov.api_key_env),
    )
    # いまの接続先とキー（入力中のものを含む）で使えるモデルを問い合わせて、選択肢にする
    url_now = ss.get(f"set_url_{prov_key}", profile.llm.base_url if same else "") or prov.base_url
    avail, why = context.available_models(LLMSettings(
        base_url=url_now.strip(), api_key=(api_key or os.getenv(prov.api_key_env, "") or prov.fallback_api_key).strip(),
        model="", kind=prov.kind))
    model = st.selectbox(
        t("set.model"), context.model_options(prov, avail, cur.model if same else ""), key=f"set_model_{prov_key}",
        accept_new_options=True,
        help=t("set.model_help_live", n=len(avail)) if avail else t("set.model_help") + (f"\n\n{why}" if why else ""))
    with st.expander(t("set.advanced"), icon=":material/tune:"):
        base_url = st.text_input("Base URL", value=(profile.llm.base_url if same else ""), key=f"set_url_{prov_key}",
                                 placeholder=prov.base_url or "https://api.anthropic.com", help=t("set.base_url_help"))
        if is_claude:
            levels = ["low", "medium", "high", "xhigh", "max"]
            effort = st.select_slider("Effort", levels, value=cur.effort if cur.effort in levels else "high",
                                      key="set_effort", help=t("set.effort_help"))
            temperature = profile.llm.temperature
        else:
            temperature = st.slider("Temperature", 0.0, 1.0, float(cur.temperature), 0.05, key="set_temp")
            effort = profile.llm.effort
        timeout = st.number_input(t("set.timeout"), 10, 900, int(cur.timeout), 10, key="set_timeout")

    def _llm_from_inputs() -> LLMSettings:
        return LLMSettings(base_url=(base_url or prov.base_url).strip(),
                           api_key=(api_key or os.getenv(prov.api_key_env, "") or prov.fallback_api_key).strip(),
                           model=(model or "").strip(), temperature=float(temperature or settings.temperature),
                           timeout=float(timeout), max_retries=settings.max_retries, kind=prov.kind,
                           effort=effort or settings.effort)

    with st.container(horizontal=True):
        if st.button(t("set.test"), icon=":material/network_check:", on_click=context.clear_models):
            try:
                test_llm = _llm_from_inputs()
                with st.spinner(t("set.testing")):
                    ids = list_models(test_llm)
                with st.spinner(t("set.testing_model", model=test_llm.model)):
                    ping(test_llm)
                st.success(t("set.test_ok", n=len(chat_models(ids))), icon=":material/check:")
            except LLMBusyError:
                st.warning(t("set.test_busy", model=test_llm.model), icon=":material/hourglass_top:")
            except LLMError as e:
                st.error(str(e))
        st.space("stretch")
        if st.button(t("common.save"), type="primary", icon=":material/save:", key="set_ai_save"):
            try:
                if api_key.strip():
                    save_env_var(prov.api_key_env, api_key.strip())
                profile.llm.provider, profile.llm.model = prov_key, (model or "").strip()
                profile.llm.base_url = (base_url or "").strip()
                profile.llm.effort = effort or ""
                profile.llm.temperature = temperature
                profile.llm.timeout = int(timeout)
                save_profile(profile)
                ss.pop(f"set_key_{prov_key}", None)
                context.flash("success", t("set.saved"))
                st.rerun()
            except (ConfigError, OSError) as e:
                st.error(str(e))
    st.caption(t("set.key_note"))

    # --- 読み上げ
    st.divider()
    sp = profile.speech
    gem = settings.providers.get("gemini")
    gem_key = (os.getenv(gem.api_key_env, "") if gem else "").strip()
    st.markdown(f"**{t('speech.title')}**")
    engine = st.segmented_control(
        t("speech.engine"), ["browser", "ai"], default=sp.engine, required=True, key="sp_engine",
        format_func=lambda k: t("speech.browser") if k == "browser" else t("speech.ai"), help=t("speech.engine_help"))
    rate = st.slider(t("speech.rate"), 0.5, 1.5, float(sp.rate), 0.05, key="sp_rate", help=t("speech.rate_help"))
    sp_model, sp_voice = sp.model, sp.voice
    if engine == "ai":
        if not gem_key:
            st.warning(t("speech.no_gemini"), icon=":material/key:")
        tts = context.tts_models(gem_key, gem.base_url) if gem else []
        current = ai_speech.pick_model(tts, sp.model)
        sp_model = st.selectbox(t("speech.model"), list(dict.fromkeys([current, *tts])), key="sp_model",
                                accept_new_options=True, help=t("speech.model_help"))
        voices = list(ai_speech.VOICES)
        sp_voice = st.selectbox(t("speech.voice"), voices, key="sp_voice",
                                index=voices.index(sp.voice) if sp.voice in voices else 0)
        st.caption(t("speech.ai_note"))
    if st.button(t("common.save"), icon=":material/save:", key="sp_save"):
        try:
            profile.speech = SpeechPrefs(engine=engine or "browser", rate=float(rate),
                                         model=(sp_model or "").strip() if engine == "ai" else sp.model,
                                         voice=(sp_voice or "") if engine == "ai" else sp.voice)
            save_profile(profile)
            context.flash("success", t("speech.saved"))
            st.rerun()
        except OSError as e:
            st.error(str(e))

# ---------------------------------------------------------------------------
# 学習データ
# ---------------------------------------------------------------------------
with tab_data:
    db = db_file(settings)
    where = db.relative_to(PROJECT_DIR).as_posix() if db.is_relative_to(PROJECT_DIR) else db.name
    st.markdown(f":material/database: `{where}`")
    counts = pd.DataFrame([{"lang": ctx.name(k), **store.counts(k)} for k in ctx.languages])
    if not counts.empty:
        st.dataframe(counts, hide_index=True, width="content", alt=t("set.counts_alt"),
                     column_config={"lang": t("set.c_lang"), "words": t("set.c_words"), "texts": t("set.c_texts")})
    with st.expander(t("set.import"), icon=":material/cloud_upload:", expanded=store.is_empty() and bool(settings.vault_root)):
        st.caption(t("set.import_help"))
        v_path = st.text_input(t("set.vault_path"), value=settings.vault_root, key="import_vault_path",
                               placeholder="C:/Users/you/Documents/Vault")
        if st.button(t("set.import_run"), disabled=not v_path.strip(), icon=":material/download:"):
            try:
                with st.spinner(t("set.importing")):
                    rep = import_vault(v_path.strip(), settings, store, ctx.languages,
                                       {registry.info(k).code: k for k in registry.languages})
                ctx.refresh()
                got = " · ".join(f"{t('import.' + k)} {v}" for k, v in rep.counts.items() if v)
                context.flash("success", t("set.imported", got=got or t("set.import_none"))
                              + (f" ({t('set.skipped', n=len(rep.skipped))})" if rep.skipped else ""))
            except (VaultImportError, StoreError, sqlite3.Error) as e:
                context.flash("error", str(e))
            st.rerun()
    st.space("small")
    if st.button(t("set.redo_setup"), icon=":material/restart_alt:", type="tertiary"):
        ss["redo_setup"] = True
        ss["setup_ui"] = i18n.language()
        st.rerun()

"""初期設定: 表示言語 → 母語 → 学ぶ言語 → 読める言語 → AI の順に選び、プロフィールを作る。

configs/profile.yaml が無いとき（初回）と、「設定」画面でやり直すときに出る。
"""

from __future__ import annotations

import html
import os

import streamlit as st

from core import i18n
from core.config_loader import ConfigError, save_env_var
from core.i18n import t
from core.languages import support
from core.learner import KnownLanguage, LLMPrefs, Profile, profile_exists, save_profile
from core.llm_analyzer import LLMError, LLMSettings, chat_models, list_models
from ui import context

ctx = context.get()
ss = st.session_state
registry, settings, profile = ctx.registry, ctx.settings, ctx.profile
STEPS = 5
langs = sorted(registry.languages, key=lambda k: registry.info(k).name)

# --- 既定値（やり直すときはいまのプロフィール、初回はブラウザの言語から）
if "su_step" not in ss:
    ss["su_step"] = 0
    redo = profile_exists()
    guess = registry.by_code((st.context.locale or "").split("-")[0].lower())
    ss["su_native"] = profile.primary if redo else guess or ("japanese" if i18n.language() == "ja" else "english")
    ss["su_learn"] = [k for k in ctx.languages] if redo else []
    ss["su_known"] = [k.language for k in profile.known] if redo else []
    ss["su_provider"] = ctx.provider_key
ss.setdefault("setup_ui", i18n.language())


def go(step: int) -> None:
    ss["su_step"] = max(0, min(STEPS - 1, step))


def dots(step: int) -> None:
    st.html('<div class="su-dots">' + "".join(f'<i class="{"on" if i <= step else ""}"></i>' for i in range(STEPS))
            + "</div>")


def question(text: str, sub: str = "") -> None:
    st.html(f'<div class="su-q">{html.escape(text)}</div>'
            + (f'<div class="su-sub" style="margin:-.4rem 0 1rem">{html.escape(sub)}</div>' if sub else ""))


def nav(next_ok: bool = True, next_label: str = "", on_next=None) -> None:
    with st.container(horizontal=True, vertical_alignment="center"):
        if step > 0:
            st.button(t("setup.back"), icon=":material/arrow_back:", on_click=go, args=(step - 1,), type="tertiary")
        st.space("stretch")
        st.button(next_label or t("setup.next"), icon=":material/arrow_forward:", type="primary", disabled=not next_ok,
                  on_click=on_next or go, args=() if on_next else (step + 1,), key=f"su_next_{step}")


def finish() -> None:
    native = ss["su_native"]
    p = profile if profile_exists() else Profile()
    p.ui = ss.get("setup_ui") or i18n.language()
    p.primary = native
    p.learning = [k for k in ss.get("su_learn", []) if k != native]
    known = {k.language: k for k in p.known}
    p.known = [known.get(k) or KnownLanguage(language=k) for k in ss.get("su_known", []) if k != native]
    prov = ss.get("su_provider") or ctx.provider_key
    model = (ss.get(f"su_model_{prov}") or "").strip()
    p.llm = LLMPrefs(**{**vars(p.llm), "provider": prov, "model": model})
    try:
        key = (ss.get("su_key") or "").strip()
        if key:
            save_env_var(settings.providers[prov].api_key_env, key)
        save_profile(p)
    except (ConfigError, OSError) as e:
        context.flash("error", str(e))
        return
    for k in [k for k in ss if str(k).startswith(("su_", "subs_"))] + ["redo_setup", "setup_ui", "_splashed", "lang"]:
        ss.pop(k, None)


step = ss["su_step"]
st.html('<div class="su-mark">BABEL<br>DISTILLERY</div>')
dots(step)

if step == 0:
    st.html(f'<div class="su-big">{html.escape(t("app.tagline"))}</div>'
            f'<div class="su-sub">{html.escape(t("setup.welcome"))}</div>')
    st.segmented_control(t("set.ui"), list(i18n.UI_LANGUAGES), key="setup_ui", required=True,
                         format_func=i18n.UI_LANGUAGES.get, persist_state="page")
    nav(next_label=t("setup.start"))

elif step == 1:
    question(t("setup.q_native"), t("setup.q_native_sub"))
    st.selectbox(t("set.native"), langs, key="su_native", format_func=lambda k: registry.info(k).choice,
                 label_visibility="collapsed", persist_state="page")
    nav(next_ok=bool(ss.get("su_native")))

elif step == 2:
    question(t("setup.q_learn"), t("set.star"))
    starred = {k for k in langs if support(k)["grammar"] or support(k)["core"]}
    opts = sorted((k for k in langs if k != ss.get("su_native")), key=lambda k: k not in starred)
    ss["su_learn"] = [k for k in ss.get("su_learn", []) if k in opts]
    st.pills(t("set.learning"), opts, selection_mode="multi", key="su_learn", label_visibility="collapsed",
             format_func=lambda k: registry.info(k).name + (" ★" if k in starred else ""),
             persist_state="page")
    nav(next_ok=bool(ss.get("su_learn")))

elif step == 3:
    question(t("setup.q_known"), t("setup.q_known_sub"))
    opts = [k for k in langs if k != ss.get("su_native") and k not in ss.get("su_learn", [])]
    ss["su_known"] = [k for k in ss.get("su_known", []) if k in opts]
    st.pills(t("set.known"), opts, selection_mode="multi", key="su_known", label_visibility="collapsed",
             format_func=lambda k: registry.info(k).name, persist_state="page")
    nav(next_label=t("setup.next") if ss.get("su_known") else t("setup.skip"))

else:
    question(t("setup.q_ai"), t("setup.q_ai_sub"))
    prov_keys = list(settings.providers)
    prov_key = st.segmented_control(t("set.provider"), prov_keys, key="su_provider", required=True,
                                    format_func=lambda k: settings.providers[k].label, label_visibility="collapsed",
                                    persist_state="page")
    prov = settings.providers[prov_key or prov_keys[0]]
    has = bool(os.getenv(prov.api_key_env))
    st.text_input(t("set.api_key"), type="password", key="su_key",
                  placeholder=t("set.key_saved") if has else (t("set.key_optional") if prov.fallback_api_key else "sk-…"),
                  help=t("set.api_key_help", env=prov.api_key_env))
    if prov.key_url:
        st.markdown(f":material/open_in_new: [{t('setup.get_key')}]({prov.key_url})")
    avail, why = context.available_models(LLMSettings(
        base_url=prov.base_url, api_key=(ss.get("su_key") or os.getenv(prov.api_key_env, "") or prov.fallback_api_key).strip(),
        model="", kind=prov.kind))
    st.selectbox(t("set.model"), context.model_options(prov, avail), key=f"su_model_{prov.key}",
                 accept_new_options=True,
                 help=t("set.model_help_live", n=len(avail)) if avail else t("set.model_help") + (f"\n\n{why}" if why else ""))
    if st.button(t("set.test"), icon=":material/network_check:", type="tertiary", on_click=context.clear_models):
        s = LLMSettings(base_url=prov.base_url, api_key=(ss.get("su_key") or os.getenv(prov.api_key_env, "")
                                                         or prov.fallback_api_key).strip(),
                        model=ss.get(f"su_model_{prov.key}") or prov.default_model, kind=prov.kind, timeout=30)
        try:
            with st.spinner(t("set.testing")):
                n = len(chat_models(list_models(s)))
            st.success(t("set.test_ok", n=n), icon=":material/check:")
        except LLMError as e:
            st.error(str(e))
    st.caption(t("set.key_note"))
    nav(next_label=t("setup.finish"), on_next=finish)

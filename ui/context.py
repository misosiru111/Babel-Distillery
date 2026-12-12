"""どの画面からも使う共有の状態（設定・プロフィール・学習データ・いま学んでいる言語）。

app.py（エントリーポイント）が毎回の実行の最初に build() で組み立て、各画面は get() で受け取る。
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
from dataclasses import dataclass

import streamlit as st

from core import i18n
from core.config_loader import ConfigError, LanguageConfig, ProviderConfig, Settings, load_settings
from core.languages import learning_languages
from core.learner import Profile, Registry, load_profile, load_registry, profile_exists
from core.llm_analyzer import LLMError, LLMSettings, Native, chat_models, list_models, model_id
from core.quiz import Quiz
from core.store import Store, StoreError, db_file
from core.vocab import WordInfo


@st.cache_resource(show_spinner=False)
def _open_store(path: str, code: int) -> Store:
    """code: Store クラスの id。コードを読み直したとき、古いクラスの Store を使い続けないため。"""
    return Store(path)


@st.cache_data(show_spinner=False, max_entries=32)
def _vocab_state(path: str, lang_key: str, stamp: int, _lang: LanguageConfig, _store: Store):
    return _store.load_words(_lang), _store.list_quizzes(lang_key)


@st.cache_data(ttl=300, show_spinner=False, max_entries=16)
def _models(kind: str, base_url: str, key_fp: str, _s: LLMSettings) -> tuple[list[str], str]:
    try:
        return chat_models(list_models(_s)), ""
    except LLMError as e:
        return [], str(e)


def available_models(s: LLMSettings) -> tuple[list[str], str]:
    """いまの接続先とキーで使えるモデルの一覧と、取れなかったときの理由（5 分キャッシュ）。

    OpenAI 互換でキーがなければ問い合わせない（Claude は SDK がログイン情報を探すので問い合わせる）。
    """
    if not s.api_key and s.kind != "anthropic":
        return [], ""
    fp = hashlib.sha256(s.api_key.encode()).hexdigest()[:16]
    return _models(s.kind, s.base_url, fp, dataclasses.replace(s, timeout=10.0, max_retries=0))


def clear_models() -> None:
    _models.clear()
    _tts.clear()


@st.cache_data(ttl=600, show_spinner=False, max_entries=4)
def _tts(key_fp: str, _s: LLMSettings) -> list[str]:
    try:
        return sorted({model_id(i) for i in list_models(_s) if "tts" in i})
    except LLMError:
        return []


def tts_models(api_key: str, base_url: str) -> list[str]:
    """Gemini のキーで使える音声合成のモデル（10 分キャッシュ。取れなければ空）。base_url: Gemini の接続先。"""
    if not api_key:
        return []
    s = LLMSettings(base_url=base_url, api_key=api_key, model="", kind="openai", timeout=10.0, max_retries=0)
    return _tts(hashlib.sha256(api_key.encode()).hexdigest()[:16], s)


def model_options(prov: ProviderConfig, avail: list[str], current: str = "") -> list[str]:
    """モデルの選択肢。一覧を取れたときは使えるものだけ（設定の候補を先に）、取れないときは設定の候補。"""
    if current and model_id(current) in avail:
        current = model_id(current)
    curated = [prov.default_model, *prov.models]
    opts = [current, *[m for m in curated if m in avail], *avail] if avail else [current, *curated]
    return [m for m in dict.fromkeys(opts) if m]


@dataclass
class Ctx:
    settings: Settings
    registry: Registry
    profile: Profile
    languages: dict[str, LanguageConfig]  # 学ぶ言語（先頭が既定）
    lang_errors: list[str]
    store: Store
    lang_key: str = ""

    # --- 学ぶ言語
    @property
    def lang(self) -> LanguageConfig:
        return self.languages[self.lang_key]

    def name(self, key: str) -> str:
        return self.registry.info(key).name

    def vocab(self, key: str | None = None) -> tuple[dict[str, WordInfo], list[Quiz]]:
        """(単語の索引, 確認テストの一覧)。書き込むとファイルの更新時刻が変わるので読み直す。"""
        key = key or self.lang_key
        lang = self.languages.get(key)
        if lang is None:
            return {}, []
        return _vocab_state(str(self.store.path), key, self.store.stamp(), lang, self.store)

    @staticmethod
    def refresh() -> None:
        _vocab_state.clear()

    def dir_labels(self, key: str | None = None) -> dict[str, str]:
        """確認テストの方向の表示名（例: 羅→和 / LA→JA）。"""
        a, b = self.registry.info(key or self.lang_key).short, self.registry.info(self.profile.primary).short
        return {"to_primary": f"{a}→{b}", "to_target": f"{b}→{a}"}

    # --- 母語
    @property
    def native(self) -> Native:
        i = self.registry.info(self.profile.primary)
        return Native(ja=i.ja, en=i.en)

    # --- 解析に使う AI
    @property
    def provider_key(self) -> str:
        k = self.profile.llm.provider
        return k if k in self.settings.providers else self.settings.default_provider

    @property
    def provider(self) -> ProviderConfig:
        return self.settings.providers[self.provider_key]

    def llm(self) -> LLMSettings:
        s, p, pr = self.settings, self.profile.llm, self.provider
        is_env_default = self.provider_key == s.default_provider
        return LLMSettings(
            base_url=(p.base_url or (s.env_base_url if is_env_default else "") or pr.base_url).strip(),
            api_key=(os.getenv(pr.api_key_env, "") or pr.fallback_api_key).strip(),
            model=(p.model or (s.env_model if is_env_default else "") or pr.default_model).strip(),
            temperature=s.temperature if p.temperature is None else p.temperature,
            timeout=float(s.timeout_seconds if p.timeout is None else p.timeout),
            max_retries=s.max_retries, kind=pr.kind, effort=p.effort or s.effort,
        )

    def has_key(self) -> bool:
        pr = self.provider
        return bool(os.getenv(pr.api_key_env) or pr.fallback_api_key)


def needs_setup() -> bool:
    return not profile_exists() or bool(st.session_state.get("redo_setup"))


def build() -> Ctx:
    """設定を読み、表示言語を決めて Ctx を返す（読めなければエラーを出して止める）。"""
    ss = st.session_state
    try:
        settings = load_settings()
        registry = load_registry()
        profile = load_profile()
    except ConfigError as e:
        st.error(str(e))
        st.stop()
    # 表示言語: 初期設定中はその選択、それ以外はプロフィール（未設定ならブラウザの言語）
    ui = ss.get("setup_ui") if needs_setup() else None
    i18n.set_language(ui or profile.ui or i18n.guess_ui(st.context.locale))
    languages, errors = learning_languages(profile, registry, settings.default_language)
    try:
        store = _open_store(str(db_file(settings)), id(Store))
    except StoreError as e:
        st.error(str(e))
        st.stop()
    ctx = Ctx(settings=settings, registry=registry, profile=profile, languages=languages,
              lang_errors=errors, store=store)
    keys = list(languages)
    if keys:
        if ss.get("lang") not in keys:
            ss["lang"] = keys[0]
        ctx.lang_key = ss["lang"]
    ss["_ctx"] = ctx
    return ctx


def get() -> Ctx:
    return st.session_state["_ctx"]


def flash(kind: str, msg: str) -> None:
    """次の実行の最初に出すお知らせ（success / info は自動で消えるトースト）。"""
    st.session_state.setdefault("_flash", []).append((kind, msg))


def show_flash() -> None:
    for kind, msg in st.session_state.pop("_flash", []):
        if kind == "success":
            st.toast(msg, icon=":material/check:")
        elif kind == "info":
            st.toast(msg, icon=":material/info:")
        else:
            getattr(st, kind)(msg)

"""学習者プロフィール・言語の登録簿・言語どうしの類似度。

プロフィール（configs/profile.yaml）は初期設定と「設定」画面で書き、git では管理しない。
副訳（主訳以外に並べる、学習者がすでに読める言語の訳）の候補選びにも使う。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core import i18n
from core.config_loader import CONFIG_DIR, ConfigError, _read_yaml

REGISTRY_PATH = CONFIG_DIR / "language_registry.yaml"
# 個人の設定（git 管理外）。無ければ初期設定を始める。環境変数 BABEL_PROFILE_PATH で別のファイルにできる
PROFILE_PATH = Path(os.environ.get("BABEL_PROFILE_PATH") or CONFIG_DIR / "profile.yaml")
PROFILE_EXAMPLE_PATH = CONFIG_DIR / "profile.example.yaml"  # 書き方の例（読み込みはしない）


@dataclass
class LangInfo:
    key: str
    ja: str
    en: str
    native: str
    code: str
    ja_label: str
    lineage: list[str]

    @property
    def name(self) -> str:
        """表示言語での名前。"""
        return self.ja if i18n.language() == "ja" else self.en

    @property
    def label(self) -> str:
        """副訳の見出し（例: 英訳 / English）。"""
        return self.ja_label if i18n.language() == "ja" else self.en

    @property
    def short(self) -> str:
        """方向の表示などに使う短い名前（例: 羅・和 / LA・JA）。"""
        if i18n.language() == "ja" and self.ja_label.endswith("訳") and len(self.ja_label) == 2:
            return self.ja_label[0]
        return self.code.upper()

    @property
    def choice(self) -> str:
        """選択肢の表示（例: Français — フランス語）。"""
        return self.native if self.native == self.name else f"{self.native} — {self.name}"


@dataclass
class KnownLanguage:
    language: str
    level: str = ""
    stage: int | None = None  # 自己申告の段階（0〜5）。ホーム画面の地図の下限になる


@dataclass
class LLMPrefs:
    provider: str = ""
    model: str = ""
    base_url: str = ""
    effort: str = ""
    temperature: float | None = None
    timeout: int | None = None


@dataclass
class SpeechPrefs:
    """文章の読み上げ。"""

    engine: str = "browser"  # browser = ブラウザの声（無料） / ai = AI の声（Gemini の音声合成）
    rate: float = 0.9  # 速さ（1 = ふつう）
    model: str = ""  # AI の声のモデル（空なら使えるものから選ぶ）
    voice: str = ""  # AI の声の種類（空なら既定）


@dataclass
class Profile:
    primary: str = "japanese"
    known: list[KnownLanguage] = field(default_factory=list)
    max_subs: int = 2
    ui: str = ""  # 表示言語（ja / en）。空なら母語から決める
    learning: list[str] = field(default_factory=list)  # 学ぶ言語（先頭が既定）
    llm: LLMPrefs = field(default_factory=LLMPrefs)
    speech: SpeechPrefs = field(default_factory=SpeechPrefs)

    def level_of(self, key: str) -> str:
        return next((k.level for k in self.known if k.language == key), "")


@dataclass
class SubLang:
    """副訳として解析に含める言語。"""

    key: str
    name: str  # 日本語での名前（解析の指示文に使う）
    code: str
    label: str
    level: str = ""


class Registry:
    def __init__(self, languages: dict[str, LangInfo], lexical: dict[frozenset, float]):
        self.languages = languages
        self.lexical = lexical

    def info(self, key: str) -> LangInfo:
        if key in self.languages:
            return self.languages[key]
        return LangInfo(key=key, ja=key, en=key, native=key, code=key[:3], ja_label=f"{key} 訳", lineage=[key])

    def similarity(self, a: str, b: str) -> tuple[float, str]:
        """(類似度 0〜1, 根拠) を返す。根拠は "lexical"（Ethnologue）または "lineage"（系統）。"""
        if a == b:
            return 1.0, "same"
        lex = self.lexical.get(frozenset((a, b)))
        la, lb = self.info(a).lineage, self.info(b).lineage
        common = 0
        for x, y in zip(la, lb):
            if x != y:
                break
            common += 1
        gen = common / max(len(la), len(lb), 1)
        if lex is not None and lex >= gen:
            return lex, "lexical"
        return round(gen, 2), "lineage"

    def sublang(self, key: str, level: str = "") -> SubLang:
        i = self.info(key)
        return SubLang(key=key, name=i.ja, code=i.code, label=i.ja_label, level=level)

    def by_code(self, code: str) -> str | None:
        return next((k for k, v in self.languages.items() if v.code == code), None)


def load_registry() -> Registry:
    data = _read_yaml(REGISTRY_PATH)
    langs: dict[str, LangInfo] = {}
    for key, v in (data.get("languages") or {}).items():
        v = v or {}
        ja = str(v.get("name", key))
        en = str(v.get("en") or key.replace("_", " ").title())
        langs[key] = LangInfo(
            key=key, ja=ja, en=en, native=str(v.get("native") or en),
            code=str(v.get("code", key[:2])),
            ja_label=str(v.get("label", f"{ja}訳")),
            lineage=[str(x) for x in (v.get("lineage") or [key])],
        )
    lexical: dict[frozenset, float] = {}
    for row in data.get("lexical_similarity") or []:
        try:
            a, b, val = row
            lexical[frozenset((str(a), str(b)))] = float(val)
        except (TypeError, ValueError) as e:
            raise ConfigError(f"language_registry.yaml: lexical_similarity {row}") from e
    return Registry(langs, lexical)


def _stage(v) -> int | None:
    try:
        return None if v is None or v == "" else max(0, min(5, int(v)))
    except (TypeError, ValueError):
        return None


def _num(v, cast):
    try:
        return None if v is None or v == "" else cast(v)
    except (TypeError, ValueError):
        return None


def profile_exists() -> bool:
    return PROFILE_PATH.exists()


def load_profile() -> Profile:
    """プロフィールを読む。まだ無ければ既定値（初期設定で選び直す。profile.example.yaml は書き方の例）。"""
    path = PROFILE_PATH
    if not path.exists():
        return Profile()
    data = _read_yaml(path)
    known = []
    for k in data.get("known_languages") or []:
        if isinstance(k, dict) and k.get("language"):
            known.append(KnownLanguage(language=str(k["language"]), level=str(k.get("level") or ""),
                                       stage=_stage(k.get("stage"))))
        elif isinstance(k, str):
            known.append(KnownLanguage(language=k))
    try:
        max_subs = max(0, int(data.get("max_sub_translations", 2)))
    except (TypeError, ValueError):
        max_subs = 2
    primary = str(data.get("primary") or "japanese")
    llm = data.get("llm") or {}
    sp = data.get("speech") or {}
    return Profile(
        primary=primary, known=[k for k in known if k.language != primary], max_subs=max_subs,
        ui=str(data.get("ui_language") or ""),
        learning=[str(x) for x in data.get("learning") or [] if str(x) != primary],
        llm=LLMPrefs(provider=str(llm.get("provider") or ""), model=str(llm.get("model") or ""),
                     base_url=str(llm.get("base_url") or ""), effort=str(llm.get("effort") or ""),
                     temperature=_num(llm.get("temperature"), float), timeout=_num(llm.get("timeout"), int)),
        speech=SpeechPrefs(engine="ai" if sp.get("engine") == "ai" else "browser",
                           rate=min(2.0, max(0.5, _num(sp.get("rate"), float) or 0.9)),
                           model=str(sp.get("model") or ""), voice=str(sp.get("voice") or "")),
    )


_PROFILE_HEADER = """\
# ===========================================================================
#  学習者プロフィール（アプリの初期設定と「設定」画面で書き換わります）
#    ui_language      : 画面の表示言語（ja / en）
#    primary          : 母語。訳・意味・解説はこの言語で書かれる
#    learning         : 学ぶ言語（先頭が既定）
#    known_languages  : すでに読める言語。解析する言語に近い順に副訳として表示される
#                       level は副訳の難しさの目安になり、その言語の文章を解析するときは
#                       「このレベルで未知の語」だけを新出単語として拾う基準にもなる
#                       stage は自己申告の段階（0〜5）。ホーム画面の地図の下限になる
#    max_sub_translations: 副訳の最大数
#    llm              : 解析に使う AI（API キーは .env に保存）
#    speech           : 文章の読み上げ（engine: browser = ブラウザの声 / ai = Gemini の音声合成、rate: 速さ）
# ===========================================================================

"""


def save_profile(p: Profile, path: Path = PROFILE_PATH) -> None:
    llm = {k: v for k, v in vars(p.llm).items() if v not in ("", None)}
    body = {
        "ui_language": p.ui or i18n.FALLBACK,
        "primary": p.primary,
        "learning": [k for k in dict.fromkeys(p.learning) if k and k != p.primary],
        "known_languages": [
            {"language": k.language, "level": k.level, **({"stage": k.stage} if k.stage is not None else {})}
            for k in p.known if k.language and k.language != p.primary
        ],
        "max_sub_translations": p.max_subs,
        **({"llm": llm} if llm else {}),
        **({"speech": sp} if (sp := {k: v for k, v in vars(p.speech).items() if v != getattr(SpeechPrefs(), k)}) else {}),
    }
    text = _PROFILE_HEADER + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000)
    path.write_text(text, encoding="utf-8", newline="\n")


def rank_known(profile: Profile, registry: Registry, target: str) -> list[tuple[KnownLanguage, float, str]]:
    """読める言語を、解析する言語に近い順に並べる（解析する言語そのものと母語は除く）。"""
    rows = [
        (k, *registry.similarity(target, k.language))
        for k in profile.known
        if k.language not in (target, profile.primary)
    ]
    return sorted(rows, key=lambda r: -r[1])


def default_subs(profile: Profile, registry: Registry, target: str) -> list[str]:
    return [k.language for k, _, _ in rank_known(profile, registry, target)][: profile.max_subs]

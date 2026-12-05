"""学習者プロフィール・言語の登録簿・言語どうしの類似度。

副訳（主訳以外に並べる、学習者がすでに読める言語の訳）の候補選びに使う。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core.config_loader import CONFIG_DIR, ConfigError, _read_yaml

REGISTRY_PATH = CONFIG_DIR / "language_registry.yaml"
PROFILE_PATH = CONFIG_DIR / "profile.yaml"  # 個人の設定（git 管理外）。無ければ example を読む
PROFILE_EXAMPLE_PATH = CONFIG_DIR / "profile.example.yaml"


@dataclass
class LangInfo:
    key: str
    name: str
    code: str
    label: str
    lineage: list[str]


@dataclass
class KnownLanguage:
    language: str
    level: str = ""
    stage: int | None = None  # 自己申告の段階（0〜5）。ホーム画面の地図の下限になる


@dataclass
class Profile:
    primary: str = "japanese"
    known: list[KnownLanguage] = field(default_factory=list)
    max_subs: int = 2

    def level_of(self, key: str) -> str:
        return next((k.level for k in self.known if k.language == key), "")


@dataclass
class SubLang:
    """副訳として解析に含める言語。"""

    key: str
    name: str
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
        return LangInfo(key=key, name=key, code=key[:3], label=f"{key} 訳", lineage=[key])

    def similarity(self, a: str, b: str) -> tuple[float, str]:
        """(類似度 0〜1, 根拠) を返す。根拠は「語彙」（Ethnologue）または「系統」。"""
        if a == b:
            return 1.0, "同一"
        lex = self.lexical.get(frozenset((a, b)))
        la, lb = self.info(a).lineage, self.info(b).lineage
        common = 0
        for x, y in zip(la, lb):
            if x != y:
                break
            common += 1
        gen = common / max(len(la), len(lb), 1)
        if lex is not None and lex >= gen:
            return lex, "語彙"
        return round(gen, 2), "系統"

    def sublang(self, key: str, level: str = "") -> SubLang:
        i = self.info(key)
        return SubLang(key=key, name=i.name, code=i.code, label=i.label, level=level)


def load_registry() -> Registry:
    data = _read_yaml(REGISTRY_PATH)
    langs: dict[str, LangInfo] = {}
    for key, v in (data.get("languages") or {}).items():
        v = v or {}
        langs[key] = LangInfo(
            key=key,
            name=str(v.get("name", key)),
            code=str(v.get("code", key[:2])),
            label=str(v.get("label", f"{v.get('name', key)}訳")),
            lineage=[str(x) for x in (v.get("lineage") or [key])],
        )
    lexical: dict[frozenset, float] = {}
    for row in data.get("lexical_similarity") or []:
        try:
            a, b, val = row
            lexical[frozenset((str(a), str(b)))] = float(val)
        except (TypeError, ValueError) as e:
            raise ConfigError(f"language_registry.yaml の lexical_similarity が不正です: {row}") from e
    return Registry(langs, lexical)


def _stage(v) -> int | None:
    try:
        return None if v is None or v == "" else max(0, min(5, int(v)))
    except (TypeError, ValueError):
        return None


def load_profile() -> Profile:
    path = PROFILE_PATH if PROFILE_PATH.exists() else PROFILE_EXAMPLE_PATH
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
    return Profile(primary=primary, known=[k for k in known if k.language != primary], max_subs=max_subs)


_PROFILE_HEADER = """\
# ===========================================================================
#  学習者プロフィール
#    primary          : 主訳（軸）の言語
#    known_languages  : すでに読める言語。解析する言語に近い順に副訳として表示される
#                       level は副訳の難しさの目安になり、その言語の文章を解析するときは
#                       「このレベルで未知の語」だけを新出単語として拾う基準にもなる
#                       stage は自己申告の段階（0〜5）。ホーム画面の地図で、確認テストの結果が
#                       まだ少ない言語の到達度の下限になる
#    max_sub_translations: 副訳の最大数
#  サイドバーの「学習者プロフィール」からも編集できます。
# ===========================================================================

"""


def save_profile(p: Profile, path: Path = PROFILE_PATH) -> None:
    body = {
        "primary": p.primary,
        "known_languages": [
            {"language": k.language, "level": k.level, **({"stage": k.stage} if k.stage is not None else {})}
            for k in p.known if k.language
        ],
        "max_sub_translations": p.max_subs,
    }
    text = _PROFILE_HEADER + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000)
    path.write_text(text, encoding="utf-8", newline="\n")


def rank_known(profile: Profile, registry: Registry, target: str) -> list[tuple[KnownLanguage, float, str]]:
    """読める言語を、解析する言語に近い順に並べる（解析する言語そのものと主訳の言語は除く）。"""
    rows = [
        (k, *registry.similarity(target, k.language))
        for k in profile.known
        if k.language not in (target, profile.primary)
    ]
    return sorted(rows, key=lambda r: -r[1])


def default_subs(profile: Profile, registry: Registry, target: str) -> list[str]:
    return [k.language for k, _, _ in rank_known(profile, registry, target)][: profile.max_subs]

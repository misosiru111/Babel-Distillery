"""設定ファイル（settings.yaml / languages/*.yaml）の読み込みと検証。

言語固有の知識はすべて configs/languages/{lang}.yaml に置き、
ここではそれを型付きのオブジェクトに変換するだけにとどめる。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values, load_dotenv
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "configs"
LANG_DIR = CONFIG_DIR / "languages"
SETTINGS_PATH = CONFIG_DIR / "settings.yaml"

# LLM 出力スキーマ側で使うため、列キーとしては使えない名前
RESERVED_COLUMN_KEYS = {"roots", "i", "role", "stem", "ending", "ending_note", "unfamiliar", "new"}

ENV_PATH = PROJECT_ROOT / ".env"


def _load_env() -> None:
    """.env を読む。API キー（*_API_KEY）だけは .env の値を OS の環境変数より優先する。

    「設定」画面で保存したキーは .env に入る。Gemini CLI などが OS に残した別のキーが
    あると、再起動後にそちらが使われて「接続テストは通るのに解析が失敗する」ことになるため。
    """
    load_dotenv(ENV_PATH)
    for k, v in dotenv_values(ENV_PATH).items():
        if k.endswith("_API_KEY") and v:
            os.environ[k] = v


_load_env()


class ConfigError(Exception):
    """設定ファイルの読み込み・検証エラー。"""


# ---------------------------------------------------------------------------
# Language config
# ---------------------------------------------------------------------------
class ColumnDef(BaseModel):
    key: str
    label: str
    description: str = ""
    format: Literal["bold", "italic", "plain"] = "plain"
    root_links: bool = False

    @field_validator("key")
    @classmethod
    def _valid_key(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v):
            raise ValueError(f"列キー '{v}' は英数字とアンダースコアのみ使用できます")
        if v in RESERVED_COLUMN_KEYS:
            raise ValueError(f"列キー '{v}' は予約語です")
        return v


class CognateDef(BaseModel):
    """語根に添える「関連語」欄の定義（例: ラテン語 → 英語の関連語）。"""

    label: str = "関連語"
    description: str = "この語根に由来する、学習者の理解に役立つ他言語の語。「単語（日本語の意味）」の形式で 2〜5 個"


class RoleDef(BaseModel):
    """行間訳ビューで色分けする「文中の役割」。"""

    key: str
    label: str
    description: str = ""
    color: str = ""  # 空ならアプリ側の既定パレット

    @field_validator("key")
    @classmethod
    def _valid_key(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", v):
            raise ValueError(f"役割キー '{v}' は小文字英数字とアンダースコアのみ使用できます")
        return v


DEFAULT_ROLES = [
    RoleDef(key="subject", label="主語", description="文の主語"),
    RoleDef(key="verb", label="述語動詞", description="文の中心となる動詞"),
    RoleDef(key="object", label="目的語", description="動詞の目的語"),
    RoleDef(key="complement", label="補語", description="主語や目的語を説明する語"),
    RoleDef(key="modifier", label="修飾語", description="名詞を修飾する語"),
    RoleDef(key="adverbial", label="状況語", description="時・場所・手段・様態などを表す語や句"),
    RoleDef(key="connector", label="つなぎ", description="接続詞・関係詞・前置詞など、語や節をつなぐ語"),
    RoleDef(key="other", label="その他", description="上記に当てはまらない語"),
]


class LanguageConfig(BaseModel):
    language_name: str
    display_name: str = ""
    target_language: str = ""  # 以前の版の設定（いまは学習者の母語を使う）
    tags: list[str] = Field(default_factory=list)
    section_label: str = "Section"
    table_columns: list[ColumnDef]
    parts_of_speech: list[str] = Field(default_factory=list)
    system_prompt: str
    root_extraction_rules: str = ""
    grammar_extraction_rules: str = ""
    root_cognates: CognateDef = Field(default_factory=CognateDef)
    # 行間訳ビュー用: 文中の役割（色分け）と、語幹・語尾や句の切り方の言語固有ルール
    sentence_roles: list[RoleDef] = Field(default_factory=lambda: [r.model_copy() for r in DEFAULT_ROLES])
    structure_rules: str = ""
    # 確認テスト用: 見出し語の書き方（辞書の慣習）と、採点で同一視する綴り（例: [j, i]）
    dictionary_entry: str = ""
    answer_equivalents: list[list[str]] = Field(default_factory=list)
    # ホーム画面の地図用: コア語彙リスト（よく使われる順の基本語。プロジェクトからの相対パス）
    core_vocab: str = ""
    # 「読む」画面の例文（初めての人が試すため）と、その出典
    sample: str = ""
    sample_title: str = ""
    # 読み上げ: ブラウザの声の言語コード（空なら言語の登録コード）と、AI の声に伝える発音の指示（英語）
    speech_lang: str = ""
    speech_style: str = ""

    @model_validator(mode="after")
    def _check(self) -> "LanguageConfig":
        if not self.table_columns:
            raise ValueError("table_columns が空です")
        keys = [c.key for c in self.table_columns]
        if len(keys) != len(set(keys)):
            raise ValueError("table_columns の key が重複しています")
        if not self.sentence_roles:
            self.sentence_roles = [r.model_copy() for r in DEFAULT_ROLES]
        role_keys = [r.key for r in self.sentence_roles]
        if len(role_keys) != len(set(role_keys)):
            raise ValueError("sentence_roles の key が重複しています")
        if "other" not in role_keys:
            self.sentence_roles.append(RoleDef(key="other", label="その他"))
        if not self.display_name:
            self.display_name = self.language_name
        if not self.tags:
            self.tags = [self.language_name, "decoding"]
        return self

    @property
    def root_link_column(self) -> str | None:
        for c in self.table_columns:
            if c.root_links:
                return c.key
        return None

    # --- よく使う列（無ければ近いもので代用）
    def _col(self, *names: str) -> str | None:
        keys = [c.key for c in self.table_columns]
        return next((n for n in names if n in keys), None)

    @property
    def surface_column(self) -> str:
        return self._col("surface") or self.table_columns[0].key

    @property
    def lemma_column(self) -> str:
        return self._col("lemma") or self.surface_column

    @property
    def grammar_column(self) -> str | None:
        return self._col("grammar")

    @property
    def meaning_column(self) -> str | None:
        return self.root_link_column or self._col("meaning")


def _read_yaml(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except FileNotFoundError as e:
        raise ConfigError(f"設定ファイルが見つかりません: {path}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"YAML の構文エラー ({path.name}): {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} のトップレベルはマッピングである必要があります")
    return data


def list_languages() -> tuple[dict[str, LanguageConfig], list[str]]:
    """languages/*.yaml をすべて読み込む。

    Returns:
        (言語名 -> 設定, 読み込みエラーメッセージのリスト)
    """
    langs: dict[str, LanguageConfig] = {}
    errors: list[str] = []
    for path in sorted(LANG_DIR.glob("*.y*ml")):
        try:
            cfg = LanguageConfig.model_validate(_read_yaml(path))
            langs[cfg.language_name] = cfg
        except ConfigError as e:
            errors.append(str(e))
        except ValidationError as e:
            msgs = "; ".join(f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors())
            errors.append(f"{path.name}: {msgs}")
    return langs, errors


# ---------------------------------------------------------------------------
# Global settings
# ---------------------------------------------------------------------------
@dataclass
class ProviderConfig:
    key: str
    label: str
    base_url: str
    api_key_env: str
    default_model: str
    models: list[str]
    fallback_api_key: str = ""
    kind: str = "openai"  # openai（OpenAI 互換） | anthropic（Claude）
    key_url: str = ""  # API キーを取得するページ（初期設定のリンク）

    def resolve_api_key(self) -> str:
        return os.getenv(self.api_key_env, "") or self.fallback_api_key


@dataclass
class VaultHeadings:
    root_examples: str = "派生語・登場例"
    grammar_overview: str = "概要"
    grammar_examples: str = "用例リスト"
    grammar_memo: str = "💡 構文・文法メモ"
    word_occurrences: str = "出現"
    test_log: str = "記録"


@dataclass
class Settings:
    vault_root: str
    texts_dir: str
    roots_dir: str
    grammar_dir: str
    headings: VaultHeadings
    date_format: str
    default_provider: str
    temperature: float
    timeout_seconds: float
    max_retries: int
    effort: str
    providers: dict[str, ProviderConfig]
    default_language: str
    max_input_chars: int
    env_model: str = ""
    env_base_url: str = ""
    warnings: list[str] = field(default_factory=list)
    words_dir: str = "40_Words"
    tests_dir: str = "50_Tests"
    quiz_batch_size: int = 10
    quiz_sentences: int = 5
    db_path: str = "library/babel.db"  # 学習データ（SQLite）。相対パスはプロジェクトのフォルダーから


def load_settings() -> Settings:
    data = _read_yaml(SETTINGS_PATH)
    vault = data.get("vault") or {}
    llm = data.get("llm") or {}
    ui = data.get("ui") or {}
    quiz = data.get("quiz") or {}
    storage = data.get("storage") or {}

    providers: dict[str, ProviderConfig] = {}
    for key, p in (llm.get("providers") or {}).items():
        p = p or {}
        models = [str(m) for m in (p.get("models") or [])]
        providers[key] = ProviderConfig(
            key=key,
            label=str(p.get("label", key)),
            base_url=str(p.get("base_url", "")),
            api_key_env=str(p.get("api_key_env", "")),
            default_model=str(p.get("default_model") or (models[0] if models else "")),
            models=models,
            fallback_api_key=str(p.get("fallback_api_key", "")),
            kind=str(p.get("kind", "openai")),
            key_url=str(p.get("key_url", "")),
        )
    if not providers:
        raise ConfigError("settings.yaml に llm.providers が定義されていません")

    warnings: list[str] = []
    default_provider = os.getenv("LLM_PROVIDER") or llm.get("default_provider") or next(iter(providers))
    if default_provider not in providers:
        warnings.append(f"既定プロバイダ '{default_provider}' が未定義のため '{next(iter(providers))}' を使用します")
        default_provider = next(iter(providers))

    h = vault.get("headings") or {}
    headings = VaultHeadings(**{k: str(v) for k, v in h.items() if k in VaultHeadings.__dataclass_fields__})

    def _num(v, default, cast):
        try:
            return cast(v)
        except (TypeError, ValueError):
            return default

    return Settings(
        vault_root=os.getenv("VAULT_ROOT_PATH") or str(vault.get("root_path") or ""),
        texts_dir=str(vault.get("texts_dir", "10_Texts")),
        roots_dir=str(vault.get("roots_dir", "20_Roots")),
        grammar_dir=str(vault.get("grammar_dir", "30_Grammar")),
        headings=headings,
        date_format=str(vault.get("date_format", "%Y-%m-%d")),
        default_provider=default_provider,
        temperature=_num(llm.get("temperature"), 0.2, float),
        timeout_seconds=_num(llm.get("timeout_seconds"), 120.0, float),
        max_retries=_num(llm.get("max_retries"), 2, int),
        effort=str(llm.get("effort", "high")),
        providers=providers,
        default_language=str(ui.get("default_language", "latin")),
        max_input_chars=_num(ui.get("max_input_chars"), 4000, int),
        env_model=os.getenv("LLM_MODEL", ""),
        env_base_url=os.getenv("LLM_BASE_URL", ""),
        warnings=warnings,
        words_dir=str(vault.get("words_dir", "40_Words")),
        tests_dir=str(vault.get("tests_dir", "50_Tests")),
        quiz_batch_size=max(1, _num(quiz.get("batch_size"), 10, int)),
        quiz_sentences=max(0, _num(quiz.get("sentences"), 5, int)),
        db_path=os.getenv("BABEL_DB_PATH") or str(storage.get("db_path") or "library/babel.db"),
    )


def save_env_var(name: str, value: str) -> None:
    """API キーなどを .env に書き（git 管理外）、いまのプロセスにも反映する。"""
    from dotenv import set_key

    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name or ""):
        raise ConfigError(f"invalid environment variable name: {name!r}")
    ENV_PATH.touch(exist_ok=True)
    set_key(str(ENV_PATH), name, value)
    os.environ[name] = value

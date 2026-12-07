"""Pydantic スキーマ定義と LLM 推論の実行。

- 分解テーブルの列は言語 YAML の table_columns から動的に Pydantic モデルを生成する。
- OpenAI 互換エンドポイント（OpenAI / Gemini / Ollama ...）に対し、
  Structured Outputs (json_schema) → JSON mode → プロンプトのみ の順でフォールバックする。
- LLM から受け取った結果は、言語非依存の静的モデル `AnalysisResult` に正規化して返す。
"""

from __future__ import annotations

import copy
import json
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

import openai
from openai import OpenAI
from pydantic import BaseModel, Field, ValidationError, create_model

from core.config_loader import LanguageConfig
from core.grammar_book import load_catalog
from core.i18n import t as _t

if TYPE_CHECKING:
    from core.learner import SubLang


# ---------------------------------------------------------------------------
# 言語非依存の結果モデル（UI / Writer が扱う形）
# ---------------------------------------------------------------------------
class TokenRow(BaseModel):
    cells: dict[str, str] = Field(default_factory=dict, description="列キー -> 値")
    roots: list[str] = Field(default_factory=list, description="この語に紐づく語根名")
    # 行間訳ビュー用（分解テーブルには表示しない）
    role: str = ""
    stem: str = ""
    ending: str = ""
    ending_note: str = ""
    # 新出単語: unfamiliar = LLM が「学習者のレベルでは未知」と判定（レベル指定時のみ）
    #           new        = UI で確定した新出フラグ（単語の一覧に未登録で、学習対象とする語）
    unfamiliar: bool = False
    new: bool = False
    # 文法の目次がある言語: この語の語形変化の型（目次の見出し id。変化しない語は空）と、
    # 変化表の照合に使う文法特徴（目次の語。母語によらず同じ語で書かれる）
    paradigm: str = ""
    features: list[str] = Field(default_factory=list)


class Segment(BaseModel):
    """訳文の一片と、それに対応する原文の語。"""

    text: str
    tokens: list[int] = Field(default_factory=list)
    role: str = ""


class SubLine(BaseModel):
    """副訳（主訳以外の言語の訳）の 1 文ぶん。"""

    language: str
    segments: list[Segment] = Field(default_factory=list)


class Sentence(BaseModel):
    """原文の 1 文（詩なら 1 行）。tokens のインデックス範囲と、その訳の segments。"""

    first_token: int
    last_token: int
    segments: list[Segment] = Field(default_factory=list)
    subs: list[SubLine] = Field(default_factory=list)


class SubTranslation(BaseModel):
    """副訳の全文。"""

    language: str
    text: str


class Group(BaseModel):
    """句・節のまとまり（括弧で囲って示す）。"""

    label: str
    first_token: int
    last_token: int
    note: str = ""
    topic: str = ""


class RootEntry(BaseModel):
    root: str = Field(description="語根（例: vent-）")
    meaning: str = Field(default="", description="語根の中心的な意味（日本語）")
    origin: str = Field(default="", description="語源・印欧祖語形・現代語の派生語例など（簡潔に）")
    derived_words: list[str] = Field(default_factory=list, description="本文中でこの語根を含む語の辞書形")
    cognates: list[str] = Field(default_factory=list, description="この語根に由来する他言語の関連語（「単語（意味）」形式）")


class GrammarPointBase(BaseModel):
    topic: str = Field(description="文法・構文パターン名（汎用的で短い名前。本文固有の語は含めない）")
    explanation: str = Field(default="", description="この文での使われ方の解説（日本語、1〜3文）")
    example: str = Field(default="", description="本文から該当箇所をそのまま抜き出した用例")


class GrammarPoint(GrammarPointBase):
    item: str = ""  # 文法の目次の見出し id（目次がない言語・どれにも当てはまらないときは空）


class AnalysisResult(BaseModel):
    translation: str
    tokens: list[TokenRow]
    roots: list[RootEntry]
    grammar_points: list[GrammarPoint]
    sentences: list[Sentence] = Field(default_factory=list)
    groups: list[Group] = Field(default_factory=list)
    sub_translations: list[SubTranslation] = Field(default_factory=list)

    def sub_text(self, language: str) -> str:
        return next((t.text for t in self.sub_translations if t.language == language), "")


@dataclass(frozen=True)
class Native:
    """学習者の母語（訳・意味・解説を書く言語）。ja は指示文に、en は出力言語の指定に使う。"""

    ja: str = "日本語"
    en: str = "Japanese"

    def fill(self, text: str) -> str:
        return (text or "").replace("{native}", self.ja)


JAPANESE = Native()


# ---------------------------------------------------------------------------
# 動的スキーマ（LLM に渡す形）
# ---------------------------------------------------------------------------
def build_llm_schema(lang: LanguageConfig, subs: Sequence[SubLang] = (), learner_level: str = "",
                     native: Native = JAPANESE) -> type[BaseModel]:
    """言語設定の table_columns から LLM 出力用の Pydantic モデルを組み立てる。

    learner_level を渡すと、語ごとに「学習者にとって未知か」の判定（unfamiliar）も求める。
    """
    token_fields: dict[str, Any] = {
        # スキーマ上は必須（strict）。受け取り時に書き漏らしがあっても空欄として扱う
        col.key: (str, Field(default="", description=native.fill(f"{col.label}: {col.description}".strip())))
        for col in lang.table_columns
    }
    token_fields["roots"] = (
        list[str],
        Field(default_factory=list, description="この語が属する語根。roots[].root と完全に同じ文字列を使う。該当なしなら空配列"),
    )
    # 役割は JSON スキーマでは enum で縛り、受け取り時は任意の文字列を許して normalize で弾く
    role_enum = {"enum": [r.key for r in lang.sentence_roles]}
    role_help = " / ".join(f"{r.key}={r.label}" for r in lang.sentence_roles)
    # 行間訳ビュー用のフィールド（並び順は LLM が書きやすい順）
    token_fields = {
        "i": (int, Field(default=-1, description="0 始まりの通し番号（出現順）")),
        **token_fields,
        "role": (str, Field(default="other", json_schema_extra=role_enum, description=f"文中での役割: {role_help}")),
        "stem": (str, Field(default="", description="語形のうち語幹の部分。stem + ending が語形と一致すること")),
        "ending": (str, Field(default="", description="語形のうち文法情報を担う語尾の部分。語尾変化がない語は空文字")),
        "ending_note": (str, Field(default="", description="語尾が示す文法情報を短く（例: 「-ō: 単数・奪格」）。語尾がなければ空文字")),
    }
    if learner_level:
        token_fields["unfamiliar"] = (
            bool, Field(default=False, description=f"学習者（{learner_level}）がこの語を知らない・あやふやだと思われるなら true"),
        )
    catalog = load_catalog(lang.language_name, localized=False)
    if catalog and catalog.paradigms:
        token_fields["paradigm"] = (str, Field(
            default="", json_schema_extra={"enum": [p.id for p in catalog.paradigms] + [""]},
            description="この語の語形変化の型（「文法の目次」の変化の型の id）。語形変化しない語・当てはまらない語は空文字",
        ))
    feats = catalog.features if catalog else []
    if feats:
        token_fields["features"] = (list[str], Field(
            default_factory=list, json_schema_extra={"items": {"type": "string", "enum": feats}},
            description="この語形が持つ文法特徴を候補からすべて選ぶ（例: 主格・単数・女性 / 3人称・複数・現在・直説法・能動態）。"
                        "母語にかかわらず候補の語をそのまま使う。該当がなければ空配列",
        ))
    Token = create_model("Token", **token_fields)  # type: ignore[call-overload]
    Root = create_model(  # type: ignore[call-overload]
        "Root",
        __base__=RootEntry,
        cognates=(list[str], Field(default_factory=list, description=native.fill(f"{lang.root_cognates.label}: {lang.root_cognates.description}"))),
    )
    Seg = create_model(  # type: ignore[call-overload]
        "Segment",
        text=(str, Field(description="訳文の一片。その文の segments の text をつなげると、その文の訳になる")),
        tokens=(list[int], Field(default_factory=list, description="この一片に対応する原文の語の i")),
        role=(str, Field(default="other", json_schema_extra=role_enum, description="この一片の文中での役割")),
    )
    sent_fields: dict[str, Any] = dict(
        first_token=(int, Field(description="この文の最初の語の i")),
        last_token=(int, Field(description="この文の最後の語の i")),
        segments=(list[Seg], Field(default_factory=list, description="この文の訳を、原文の語と対応する短いまとまりに区切ったもの（訳文の語順で）")),
    )
    top_extra: dict[str, Any] = {}
    if subs:
        sub_enum = {"enum": [x.key for x in subs]}
        SubL = create_model(  # type: ignore[call-overload]
            "SubLine",
            language=(str, Field(json_schema_extra=sub_enum, description="副訳の言語")),
            segments=(list[Seg], Field(default_factory=list, description="この文の副訳を segments と同じ規則で区切ったもの（副訳の語順で）")),
        )
        sent_fields["subs"] = (list[SubL], Field(default_factory=list, description="この文の副訳（指定された副訳の言語ごとに 1 つ）"))
        SubT = create_model(  # type: ignore[call-overload]
            "SubTranslation",
            language=(str, Field(json_schema_extra=sub_enum, description="副訳の言語")),
            text=(str, Field(description="原文全体の副訳")),
        )
        top_extra["sub_translations"] = (list[SubT], Field(default_factory=list, description="原文全体の副訳（言語ごとに 1 つ）"))
    Sent = create_model("Sentence", **sent_fields)  # type: ignore[call-overload]
    Grp = create_model(  # type: ignore[call-overload]
        "Group",
        label=(str, Field(description="まとまりの短い名前（例: 前置詞句、関係詞節、独立奪格）")),
        first_token=(int, Field(description="まとまりの最初の語の i")),
        last_token=(int, Field(description="まとまりの最後の語の i")),
        note=(str, Field(default="", description="初学者向けの一言解説（1 文）")),
        topic=(str, Field(default="", description="grammar_points の topic と対応する場合はその topic。なければ空文字")),
    )

    GP: Any = GrammarPointBase
    if catalog:
        GP = create_model(  # type: ignore[call-overload]
            "GrammarPoint", __base__=GrammarPointBase,
            item=(str, Field(default="", json_schema_extra={"enum": list(catalog.items) + [""]},
                             description="この文法事項がいちばんよく当てはまる「文法の目次」の見出し id。どれにも当てはまらなければ空文字")),
        )
    return create_model(  # type: ignore[call-overload]
        "TextAnalysis",
        translation=(str, Field(description=f"原文全体の自然な{native.ja}訳")),
        tokens=(list[Token], Field(description="原文の語を出現順に分解したテーブル")),
        roots=(list[Root], Field(description="抽出した重要語根")),
        grammar_points=(list[GP], Field(description="特筆すべき構文・文法事項")),
        sentences=(list[Sent], Field(default_factory=list, description="原文を文（詩の場合は行）ごとに区切ったもの。訳との対応付きで、全体を出現順に覆う")),
        groups=(list[Grp], Field(default_factory=list, description="構造をつかむのに役立つ句・節のまとまり")),
        **top_extra,
    )


def _inline_refs(schema: dict) -> dict:
    """$ref を展開して $defs を除去する（Gemini 等 $ref 非対応のエンドポイント向け）。"""
    defs = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return resolve(copy.deepcopy(defs[name]))
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def _strictify(node: Any) -> None:
    """OpenAI Structured Outputs の strict モード要件を満たすよう schema を整える。"""
    if not isinstance(node, dict):
        return
    node.pop("default", None)
    if node.get("type") == "object":
        props = node.get("properties", {})
        node["additionalProperties"] = False
        node["required"] = list(props.keys())
        for v in props.values():
            _strictify(v)
    if "items" in node:
        _strictify(node["items"])
    for k in ("anyOf", "allOf", "oneOf"):
        for v in node.get(k, []):
            _strictify(v)


def json_schema_for(model: type[BaseModel]) -> dict:
    schema = _inline_refs(model.model_json_schema())
    _strictify(schema)
    return schema


# ---------------------------------------------------------------------------
# エラー
# ---------------------------------------------------------------------------
class LLMError(Exception):
    """ユーザーにそのまま表示できるメッセージを持つ例外。"""


class LLMBusyError(LLMError):
    """AI のサーバーが混雑している（時間をおけば通る見込みがある）。"""


def _friendly_error(e: Exception, *, model: str, base_url: str, timeout: float) -> LLMError:
    if isinstance(e, openai.APITimeoutError):
        return LLMError(_t("err.timeout", s=f"{timeout:.0f}"))
    if isinstance(e, openai.APIConnectionError):
        hint = " " + _t("err.ollama_hint") if "11434" in base_url else ""
        return LLMError(_t("err.connect", url=base_url) + hint)
    if isinstance(e, openai.AuthenticationError):
        return LLMError(_t("err.auth"))
    if isinstance(e, openai.PermissionDeniedError):
        return LLMError(_t("err.permission"))
    if isinstance(e, openai.NotFoundError):
        return LLMError(_t("err.model_not_found", model=model))
    if isinstance(e, openai.RateLimitError):
        return LLMError(_t("err.rate_limit"))
    if _busy(e):
        return LLMBusyError(_t("err.busy", code=e.status_code, model=model))
    if isinstance(e, openai.APIStatusError):
        return LLMError(_t("err.api", code=e.status_code, msg=_short(str(e))))
    return LLMError(_t("err.unexpected", msg=f"{type(e).__name__}: {_short(str(e))}"))


# 混雑（Gemini の 503 "high demand" など）は数秒〜数十秒で収まることが多い。
# SDK の自動再試行（約 1 秒）で足りないときに、この秒数ずつ待って呼び直す。
_BUSY_WAITS = (5.0, 12.0)


def _busy(e: Exception) -> bool:
    """AI のサーバーが混雑している（503 / 529）。"""
    return isinstance(e, openai.APIStatusError) and e.status_code in (503, 529)


def _create(client: OpenAI, kwargs: dict[str, Any], waits: list[float]) -> Any:
    """chat.completions.create。混雑なら waits を先頭から使って待ち、呼び直す（waits は使い切り）。"""
    while True:
        try:
            return client.chat.completions.create(**kwargs)
        except openai.APIStatusError as e:
            if not (_busy(e) and waits):
                raise
            time.sleep(waits.pop(0))


def _short(s: str, n: int = 300) -> str:
    return s if len(s) <= n else s[:n] + "…"


# ---------------------------------------------------------------------------
# Analyzer
# ---------------------------------------------------------------------------
@dataclass
class LLMSettings:
    base_url: str
    api_key: str
    model: str
    temperature: float = 0.2
    timeout: float = 120.0
    max_retries: int = 2
    # "openai" = OpenAI 互換エンドポイント / "anthropic" = Claude（公式 anthropic SDK）
    kind: str = "openai"
    # Claude 用: 推論の深さ（low / medium / high / xhigh / max）
    effort: str = "high"


# (base_url, model) ごとに成功した出力モードを覚えておき、無駄な失敗呼び出しを避ける
_MODE_CACHE: dict[tuple[str, str], str] = {}
_MODES = ("json_schema", "json_object", "prompt")


def make_client(s: LLMSettings) -> OpenAI:
    return OpenAI(
        base_url=s.base_url or None,
        api_key=s.api_key or "not-needed",
        timeout=s.timeout,
        max_retries=s.max_retries,
    )


def list_models(s: LLMSettings) -> list[str]:
    """接続テストを兼ねてモデル一覧を取得する。"""
    if s.kind == "anthropic":
        from core import claude_backend

        return claude_backend.list_models(s)
    try:
        client = make_client(s)
        return sorted(m.id for m in client.models.list())
    except Exception as e:  # noqa: BLE001
        raise _friendly_error(e, model=s.model, base_url=s.base_url, timeout=s.timeout) from e


# 文章の解析に使えないモデル（埋め込み・音声・画像・動画・リアルタイムなど）
_NON_CHAT = re.compile(
    r"embed|tts|whisper|dall-e|imagen|image|veo|sora|audio|realtime|transcri|moderation|aqa|lyria|live|robotics"
    r"|search|computer-use|davinci|babbage|banana|genie", re.I)


def model_id(name: str) -> str:
    """Gemini の一覧の「models/…」を、呼び出しにもそのまま使える短い名前にする。"""
    return name[len("models/"):] if name.startswith("models/") else name


def chat_models(ids: Sequence[str]) -> list[str]:
    """モデル一覧から、文章の解析に使えるものだけを残す。"""
    return sorted(dict.fromkeys(model_id(i) for i in ids if not _NON_CHAT.search(i)))


def ping(s: LLMSettings) -> None:
    """選んだモデルに短い文を送り、実際に応答できるかを確かめる（接続テスト用）。

    モデル一覧の取得だけでは、モデル名の誤り・権限・混雑（503）がわからないため。
    Raises: LLMError
    """
    if s.kind == "anthropic" or not s.model:
        return
    try:
        make_client(s).chat.completions.create(
            model=s.model, messages=[{"role": "user", "content": "Reply with OK."}])
    except Exception as e:  # noqa: BLE001
        raise _friendly_error(e, model=s.model, base_url=s.base_url, timeout=s.timeout) from e


def output_language_rule(native: Native) -> str:
    return (
        f"## 出力言語 / Output language\n"
        f"- 訳・意味・品詞と文法情報・解説・注・訳文の区切り（segments）など、自然言語で書く欄はすべて{native.ja}で書く"
        "（原文の語形・辞書形・語根を除く）。\n"
        f"- Write every natural-language field (translations, meanings, grammatical labels, explanations, notes, "
        f"segments) in {native.en}. Keep source-language forms, lemmas and roots as they are."
    )


def build_system_prompt(
    lang: LanguageConfig, schema: dict | None, subs: Sequence[SubLang] = (), learner_level: str = "",
    native: Native = JAPANESE,
) -> str:
    cols = "\n".join(f"- `{c.key}`（{c.label}）: {c.description}" for c in lang.table_columns)
    parts = [
        lang.system_prompt.strip(),
        "## 語根の抽出基準\n" + (lang.root_extraction_rules.strip() or "- 重要な語根を抽出する。"),
        "## 構文・文法事項の抽出基準\n" + (lang.grammar_extraction_rules.strip() or "- 特筆すべき構文を抽出する。"),
        "## 分解テーブル（tokens）の各フィールド\n" + cols,
    ]
    if lang.parts_of_speech and native.ja == "日本語":
        parts.append("## 使用する品詞名\n" + "、".join(lang.parts_of_speech))
    parts.append(
        f"## 語根の関連語（roots[].cognates ＝「{lang.root_cognates.label}」）\n"
        f"- {lang.root_cognates.description}\n"
        "- 語源的に本当に関連するものだけを挙げる（見た目が似ているだけの偶然の一致は入れない）。"
    )
    roles = "\n".join(f"  - `{r.key}`（{r.label}）: {r.description}" for r in lang.sentence_roles)
    parts.append(
        "## 構造の可視化データ（初学者向けの行間訳表示に使う）\n"
        "- tokens[].i は 0 始まりの通し番号。sentences / groups / segments ではこの i で語を指す。\n"
        "- tokens[].role は文中での役割。次から選ぶ:\n" + roles + "\n"
        "- tokens[].stem / ending: 語形を語幹と、文法情報を担う語尾に分ける。stem + ending は語形と完全に一致させる"
        "（大文字・小文字も原文のまま）。語尾変化のない語は ending を空にする。\n"
        "- tokens[].ending_note: その語尾が何を示すかを短く（例: 「-ō: 単数・奪格」）。\n"
        "- sentences: 原文を文ごと（詩・歌詞は行ごと）に出現順で区切る。全体で tokens をもれなく覆う。\n"
        "  - segments は、その文の訳を原文の語と対応する短いまとまり（文節程度）に区切ったもの。"
        "訳文の語順で並べ、text をつなげるとその文の訳になるようにする。\n"
        "  - 原文のどの語も、なるべくいずれかの segment に対応させる。\n"
        "  - translation は、すべての sentences の segments の text をつなげたものと一致させる。\n"
        "- groups: 構造をつかむ助けになる句・節のまとまり（前置詞句、関係詞節、離れた語どうしの一致 など）。"
        "1 文につき 0〜3 個、重なりは入れ子のみ。自明なものは入れない。"
        + ("\n" + lang.structure_rules.strip() if lang.structure_rules.strip() else "")
    )
    if subs:
        lines = []
        for x in subs:
            lvl = f"学習者のレベル: {x.level}。このレベルで無理なく読める語彙・構文にする" if x.level else "平易な語彙・構文にする"
            lines.append(f"  - `{x.key}`（{x.name}・{x.label}）: {lvl}")
        parts.append(
            f"## 副訳（主訳の{native.ja}訳に加えて並べる、学習者がすでに読める言語の訳）\n"
            "- 次の言語でも訳す:\n" + "\n".join(lines) + "\n"
            "- 副訳は原文の理解を助けるためのもの。自然さよりも、原文の語順・構造・語の対応が透けて見えることを優先した直訳寄りにする"
            "（ただし文法的に正しい文にする）。原文と同根の語（cognate）が自然に使えるときはそれを選ぶ。\n"
            "- sub_translations[].text は全体の副訳。sentences[].subs はその文の副訳を、主訳の segments と同じ規則で区切ったもの"
            "（副訳の語順で並べ、tokens で原文の語と対応させる）。"
        )
    if learner_level:
        parts.append(
            "## 学習者にとっての新出語（tokens[].unfamiliar）\n"
            f"- 学習者のこの言語のレベル: {learner_level}\n"
            "- このレベルの学習者が知らない、または意味があやふやだと思われる語だけ true にする。"
            "基本語彙・このレベルで習得済みと考えられる語は false。"
        )
    catalog = load_catalog(lang.language_name, localized=False)
    if catalog:
        toc = "\n".join(
            f"- {ch}: " + " / ".join(f"`{it.id}` {it.title}" for it in items) for ch, items in catalog.chapters
        )
        para = ""
        if catalog.paradigms:
            para = (
                "- tokens[].paradigm: 語形変化する語（名詞・形容詞・代名詞・動詞・分詞など）に、その語の変化の型の id を入れる"
                "（候補: " + "、".join(f"`{p.id}`" for p in catalog.paradigms) + "）。"
                "語形ではなく語そのものの型を選ぶ（受動態や接続法の形でも、動詞なら活用の型）。変化しない語は空文字。\n"
            )
        feats = ""
        if catalog.features:
            feats = (
                "- tokens[].features: 語形変化する語に、その語形が持つ文法特徴を候補の語からすべて選んで入れる"
                "（候補: " + "、".join(catalog.features) + "）。学習者の母語にかかわらず、候補の語をそのまま使う。\n"
            )
        parts.append(
            "## 文法の目次（学習者の文法書の見出し）\n"
            "- grammar_points[].item: その文法事項がいちばんよく当てはまる見出しの id。どれにも当てはまらなければ空文字。"
            "topic はその事項の短い名前（見出しと同じでなくてよい）。\n"
            + para + feats + "### 見出し\n" + toc
        )
    parts.append(
        "## 出力形式\n"
        "- 指定された JSON スキーマに厳密に従う JSON オブジェクトのみを出力する。前置き・後書き・コードフェンスは不要。\n"
        "- tokens[].roots には roots[].root と完全に同じ文字列を入れる。"
    )
    parts.append(output_language_rule(native))
    if schema is not None:
        parts.append(_schema_section(schema))
    return native.fill("\n\n".join(parts))


def _schema_section(schema: dict) -> str:
    return "## JSON スキーマ\n```json\n" + json.dumps(schema, ensure_ascii=False, indent=1) + "\n```"


def build_user_prompt(lang: LanguageConfig, source_text: str, title: str = "") -> str:
    ctx = f"出典: {title}\n" if title else ""
    return f"{ctx}以下の {lang.display_name} の原文を解析してください。\n\n<source>\n{source_text.strip()}\n</source>"


def _extract_json(text: str) -> str:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("応答に JSON オブジェクトが含まれていません")
    return text[start : end + 1]


def call_structured(
    system: str,
    user: str,
    Model: type[BaseModel],
    s: LLMSettings,
    *,
    name: str = "output",
    effort: str | None = None,
    too_long: str = "",
) -> tuple[BaseModel, str]:
    """system / user プロンプトで LLM を呼び、Model の形に検証済みの出力を返す。

    OpenAI 互換は json_schema → json_object → プロンプトのみ の順でフォールバック、
    Claude は公式 SDK の構造化出力を使う。

    Returns:
        (検証済みの出力, 使用した出力モード)
    Raises:
        LLMError: ユーザー向けメッセージ付きのエラー
    """
    if not s.model:
        raise LLMError(_t("err.no_model"))
    schema = json_schema_for(Model)
    too_long = too_long or _t("err.too_long")
    if s.kind == "anthropic":
        from core import claude_backend

        return claude_backend.call_structured(system, user, Model, schema, s, effort=effort, too_long=too_long)
    client = make_client(s)

    cache_key = (s.base_url, s.model)
    modes = list(_MODES)
    if cache_key in _MODE_CACHE:
        cached = _MODE_CACHE[cache_key]
        modes = [cached] + [m for m in modes if m != cached]

    failures: list[str] = []
    waits = list(_BUSY_WAITS)
    busy: Exception | None = None
    for mode in modes:
        system_prompt = system if mode == "json_schema" else system + "\n\n" + _schema_section(schema)
        kwargs: dict[str, Any] = dict(
            model=s.model,
            temperature=s.temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user},
            ],
        )
        if mode == "json_schema":
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": schema},
            }
        elif mode == "json_object":
            kwargs["response_format"] = {"type": "json_object"}

        try:
            resp = _create(client, kwargs, waits)
        except (openai.BadRequestError, openai.UnprocessableEntityError) as e:
            # response_format 非対応などはモードを落として再試行
            failures.append(f"[{mode}] {_short(str(e), 160)}")
            continue
        except Exception as e:  # noqa: BLE001
            if _busy(e) and mode == "json_schema" and mode != modes[-1]:
                # 待っても混雑が続くときは、制約の軽い json_object でもう一度だけ試す
                busy = e
                failures.append(f"[{mode}] {_short(str(e), 160)}")
                continue
            raise _friendly_error(e, model=s.model, base_url=s.base_url, timeout=s.timeout) from e

        if not resp.choices:
            failures.append(f"[{mode}] 空の応答")
            continue
        choice = resp.choices[0]
        msg = choice.message
        if getattr(msg, "refusal", None):
            raise LLMError(_t("err.refusal", msg=msg.refusal))
        if choice.finish_reason == "length":
            raise LLMError(too_long)

        try:
            raw = Model.model_validate_json(_extract_json(msg.content or ""))
        except (ValueError, ValidationError) as e:
            failures.append(f"[{mode}] 応答の検証に失敗: {_short(str(e), 160)}")
            continue

        _MODE_CACHE[cache_key] = mode
        return raw, mode

    if busy is not None:
        raise _friendly_error(busy, model=s.model, base_url=s.base_url, timeout=s.timeout) from busy
    raise LLMError(_t("err.no_valid_output") + "\n" + "\n".join(failures))


def analyze(
    source_text: str,
    lang: LanguageConfig,
    s: LLMSettings,
    title: str = "",
    subs: Sequence[SubLang] = (),
    learner_level: str = "",
    native: Native = JAPANESE,
) -> tuple[AnalysisResult, str]:
    """原文を解析する。

    Returns:
        (正規化済みの解析結果, 使用した出力モード)
    Raises:
        LLMError: ユーザー向けメッセージ付きのエラー
    """
    if not source_text.strip():
        raise LLMError(_t("err.empty_source"))
    Model = build_llm_schema(lang, subs, learner_level, native)
    raw, mode = call_structured(
        build_system_prompt(lang, None, subs, learner_level, native),
        build_user_prompt(lang, source_text, title),
        Model, s, name="text_analysis",
        too_long=_t("err.too_long_source"),
    )
    return normalize(raw, lang), mode


# ---------------------------------------------------------------------------
# 正規化
# ---------------------------------------------------------------------------
def root_key(name: str) -> str:
    """語根の同一性判定用キー（大小文字・ハイフン・長音記号の揺れを吸収）。"""
    import unicodedata

    n = unicodedata.normalize("NFKD", name)
    n = "".join(ch for ch in n if not unicodedata.combining(ch))
    return re.sub(r"[\s\-‐–—_*\[\]]", "", n).lower()


def clean_root_name(name: str) -> str:
    return re.sub(r"^\[\[|\]\]$", "", (name or "").strip()).strip()


def normalize(raw: BaseModel | dict, lang: LanguageConfig) -> AnalysisResult:
    """LLM 出力（または UI で編集した dict）を整える。

    tokens は {列キー: 値, ..., "roots": [...]} の形を受け取る。
    """
    data = raw.model_dump() if isinstance(raw, BaseModel) else raw
    col_keys = [c.key for c in lang.table_columns]
    lemma_key = "lemma" if "lemma" in col_keys else col_keys[0]

    # 語根: 名前を整え、重複をまとめる
    roots: dict[str, RootEntry] = {}
    for r in data.get("roots", []):
        name = clean_root_name(r.get("root", ""))
        if not name:
            continue
        k = root_key(name)
        if k in roots:
            ex = roots[k]
            ex.derived_words = _dedupe(ex.derived_words + r.get("derived_words", []))
            ex.meaning = ex.meaning or r.get("meaning", "")
            ex.origin = ex.origin or r.get("origin", "")
            ex.cognates = _dedupe(ex.cognates + (r.get("cognates") or []))
        else:
            roots[k] = RootEntry(
                root=name,
                meaning=(r.get("meaning") or "").strip(),
                origin=(r.get("origin") or "").strip(),
                derived_words=_dedupe(r.get("derived_words", [])),
                cognates=_dedupe(r.get("cognates") or []),
            )

    role_keys = {r.key for r in lang.sentence_roles}
    catalog = load_catalog(lang.language_name, localized=False)
    item_ids = set(catalog.items) if catalog else set()
    paradigm_ids = {p.id for p in catalog.paradigms} if catalog else set()
    feature_set = set(catalog.features) if catalog else set()
    tokens: list[TokenRow] = []
    for t in data.get("tokens", []):
        cells = {k: str(t.get(k, "") or "").strip() for k in col_keys}
        extra = {
            "role": t.get("role") if t.get("role") in role_keys else "",
            "stem": str(t.get("stem") or ""),
            "ending": str(t.get("ending") or ""),
            "ending_note": str(t.get("ending_note") or "").strip(),
            "unfamiliar": bool(t.get("unfamiliar")),
            "new": bool(t.get("new")),
            "paradigm": t.get("paradigm") if t.get("paradigm") in paradigm_ids else "",
            "features": _dedupe([f for f in (t.get("features") or []) if f in feature_set]),
        }
        refs: list[str] = []
        for ref in t.get("roots", []) or []:
            ref = clean_root_name(ref)
            if not ref:
                continue
            k = root_key(ref)
            if k not in roots:  # 語根リストに無い参照は最小限のエントリを補う
                roots[k] = RootEntry(root=ref, meaning="", origin="", derived_words=[], cognates=[])
            canonical = roots[k].root
            if cells.get(lemma_key):
                roots[k].derived_words = _dedupe(roots[k].derived_words + [cells[lemma_key]])
            refs.append(canonical)
        tokens.append(TokenRow(cells=cells, roots=_dedupe(refs), **extra))

    grammar: dict[str, GrammarPoint] = {}
    for g in data.get("grammar_points", []):
        topic = (g.get("topic") or "").strip()
        if not topic or topic in grammar:
            continue
        item = str(g.get("item") or "").strip()
        if item not in item_ids:  # 目次にない id・未指定は、名前から振り分けを試みる
            item = catalog.match(topic) if catalog else ""
        grammar[topic] = GrammarPoint(
            topic=topic,
            explanation=(g.get("explanation") or "").strip(),
            example=(g.get("example") or "").strip(),
            item=item,
        )

    sentences, groups = _normalize_structure(data, len(tokens), role_keys, set(grammar))
    subs_out: list[SubTranslation] = []
    for t in data.get("sub_translations", []) or []:
        lg, tx = str(t.get("language") or "").strip(), str(t.get("text") or "").strip()
        if lg and tx and all(x.language != lg for x in subs_out):
            subs_out.append(SubTranslation(language=lg, text=tx))
    return AnalysisResult(
        translation=(data.get("translation") or "").strip(),
        tokens=tokens,
        roots=list(roots.values()),
        grammar_points=list(grammar.values()),
        sentences=sentences,
        groups=groups,
        sub_translations=subs_out,
    )


def _normalize_structure(
    data: dict, n: int, role_keys: set[str], topics: set[str]
) -> tuple[list[Sentence], list[Group]]:
    """sentences / groups の語番号を検証し、文が tokens を隙間なく覆うように整える。"""
    if n == 0:
        return [], []
    # LLM の i -> 実際の位置。i が一意に振られていなければ位置をそのまま使う
    raw_tokens = data.get("tokens", [])
    ids = [t.get("i") for t in raw_tokens]
    by_i = {i: p for p, i in enumerate(ids) if isinstance(i, int)}
    use_i = len(by_i) == len(raw_tokens) == n

    def pos(i: Any) -> int | None:
        if not isinstance(i, int):
            return None
        if use_i:
            return by_i.get(i)
        return i if 0 <= i < n else None

    def segments_of(raw_segs: Any) -> list[Segment]:
        segs = []
        for g in raw_segs or []:
            text = str(g.get("text") or "")
            if not text.strip():
                continue
            toks = sorted({p for p in (pos(x) for x in g.get("tokens", []) or []) if p is not None})
            role = g.get("role") if g.get("role") in role_keys else ""
            segs.append(Segment(text=text, tokens=toks, role=role))
        return segs

    sentences: list[Sentence] = []
    for s in data.get("sentences", []) or []:
        a, b = pos(s.get("first_token")), pos(s.get("last_token"))
        if a is None or b is None or a > b:
            continue
        sub_lines: list[SubLine] = []
        for sl in s.get("subs", []) or []:
            lg = str(sl.get("language") or "").strip()
            if lg and all(x.language != lg for x in sub_lines):
                sub_lines.append(SubLine(language=lg, segments=segments_of(sl.get("segments"))))
        sentences.append(Sentence(first_token=a, last_token=b, segments=segments_of(s.get("segments")), subs=sub_lines))

    # 出現順に並べ、重なりと隙間をなくす（各文は次の文の直前まで）
    sentences.sort(key=lambda s: s.first_token)
    cleaned: list[Sentence] = []
    for s in sentences:
        if cleaned and s.first_token <= cleaned[-1].last_token:
            if s.last_token <= cleaned[-1].last_token:
                cleaned[-1].segments += s.segments
                for sl in s.subs:
                    tgt = next((x for x in cleaned[-1].subs if x.language == sl.language), None)
                    if tgt:
                        tgt.segments += sl.segments
                    else:
                        cleaned[-1].subs.append(sl)
                continue
            s.first_token = cleaned[-1].last_token + 1
        cleaned.append(s)
    if cleaned:
        cleaned[0].first_token = 0
        for prev, nxt in zip(cleaned, cleaned[1:]):
            prev.last_token = nxt.first_token - 1
        cleaned[-1].last_token = n - 1

    groups: list[Group] = []
    for g in data.get("groups", []) or []:
        a, b = pos(g.get("first_token")), pos(g.get("last_token"))
        label = str(g.get("label") or "").strip()
        if a is None or b is None or a > b or not label:
            continue
        topic = str(g.get("topic") or "").strip()
        groups.append(Group(label=label, first_token=a, last_token=b,
                            note=str(g.get("note") or "").strip(), topic=topic if topic in topics else ""))
    return cleaned, groups


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for i in items:
        i = (i or "").strip()
        if i and i not in seen:
            seen.add(i)
            out.append(i)
    return out

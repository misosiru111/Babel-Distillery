"""Claude（Anthropic API）バックエンド。

OpenAI 互換の口ではなく公式の `anthropic` SDK で呼び出す。
- 構造化出力: output_config.format（json_schema）で JSON を保証
- 長い分解テーブルでもタイムアウトしないようストリーミングで受信
- 安全分類器で拒否された場合はサーバー側フォールバック（fallbacks: "default"）で別モデルが続行
"""

from __future__ import annotations

from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from core.i18n import t as _t
from core.llm_analyzer import LLMError, LLMSettings, _short

MAX_TOKENS = 64000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# サーバー側フォールバックに対応するモデル
_FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


def _client(s: LLMSettings) -> anthropic.Anthropic:
    # api_key 未指定なら SDK が ANTHROPIC_API_KEY / `ant auth login` のプロファイル等を自動解決する
    return anthropic.Anthropic(
        api_key=s.api_key or None,
        base_url=s.base_url or None,
        timeout=s.timeout,
        max_retries=s.max_retries,
    )


def _friendly(e: Exception, s: LLMSettings) -> LLMError:
    if isinstance(e, anthropic.APITimeoutError):
        return LLMError(_t("err.timeout", s=f"{s.timeout:.0f}"))
    if isinstance(e, anthropic.AuthenticationError):
        return LLMError(_t("err.auth"))
    if isinstance(e, anthropic.PermissionDeniedError):
        return LLMError(_t("err.permission"))
    if isinstance(e, anthropic.NotFoundError):
        return LLMError(_t("err.model_not_found", model=s.model))
    if isinstance(e, anthropic.RateLimitError):
        return LLMError(_t("err.rate_limit"))
    if isinstance(e, anthropic.APIStatusError):
        return LLMError(_t("err.api", code=e.status_code, msg=_short(str(e))))
    if isinstance(e, anthropic.APIConnectionError):
        return LLMError(_t("err.connect", url=s.base_url or "https://api.anthropic.com"))
    if isinstance(e, anthropic.AnthropicError):
        return LLMError(_t("err.unexpected", msg=_short(str(e))))
    return LLMError(_t("err.unexpected", msg=f"{type(e).__name__}: {_short(str(e))}"))


def list_models(s: LLMSettings) -> list[str]:
    try:
        return sorted(m.id for m in _client(s).models.list())
    except Exception as e:  # noqa: BLE001
        raise _friendly(e, s) from e


def call_structured(
    system: str,
    user: str,
    Model: type[BaseModel],
    schema: dict,
    s: LLMSettings,
    *,
    effort: str | None = None,
    too_long: str = "",
) -> tuple[BaseModel, str]:
    effort = effort or s.effort
    effort = effort if effort in EFFORT_LEVELS else "high"
    kwargs: dict[str, Any] = dict(
        model=s.model,
        max_tokens=MAX_TOKENS,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    use_fallback = s.model in _FALLBACK_MODELS and not s.base_url
    if use_fallback:
        # 拒否された場合、拒否カテゴリに応じた別モデルが同じリクエストを続行する
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["fallbacks"] = "default"

    client = _client(s)
    try:
        if use_fallback:
            with client.beta.messages.stream(**kwargs) as stream:
                msg = stream.get_final_message()
        else:
            with client.messages.stream(**kwargs) as stream:
                msg = stream.get_final_message()
    except Exception as e:  # noqa: BLE001
        raise _friendly(e, s) from e

    if msg.stop_reason == "refusal":
        detail = getattr(msg, "stop_details", None)
        reason = f"（{detail.category}）" if detail and getattr(detail, "category", None) else ""
        raise LLMError(_t("err.refusal", msg=reason))
    if msg.stop_reason == "max_tokens":
        raise LLMError(too_long or _t("err.too_long"))

    text = "".join(b.text for b in msg.content if b.type == "text")
    try:
        raw = Model.model_validate_json(text)
    except (ValueError, ValidationError) as e:
        raise LLMError(_t("err.no_valid_output") + f" {_short(str(e), 200)}") from e

    mode = f"claude · json_schema · effort {effort}"
    if msg.model and msg.model != s.model:
        mode += f" · served by {msg.model}"
    return raw, mode

"""文章の読み上げ（AI の声）: Gemini の音声合成で文ごとの音声を作り、ファイルに保存して再利用する。

ブラウザの声（Web Speech API、無料）はブラウザの中だけで鳴らすので、ここでは扱わない（ui/speech.py）。

- 発音の指示（例: 教会式のラテン語）は「DIRECTOR'S NOTES」に、読む文は「TRANSCRIPT」に分けて渡す。
  指示を文の前にそのまま書くと、指示まで読み上げてしまうため。
- 保存先は学習データのファイルと同じフォルダーの speech/（git 管理外）。
  同じ文・同じ声・同じ指示なら、作り直さずに保存した音声を使う（料金がかからない）。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

from core.i18n import t as _t
from core.llm_analyzer import LLMBusyError, LLMError

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# 使えるものの中から、この順に選ぶ（「設定」で変えられる）
PREFERRED_MODELS = ("gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts")
VOICES = ("Kore", "Aoede", "Leda", "Zephyr", "Charon", "Puck", "Fenrir", "Orus")
DEFAULT_VOICE = "Kore"
_BUSY_WAITS = (3.0, 8.0)


def pick_model(available: list[str], chosen: str = "") -> str:
    """使う音声合成のモデル。指定があればそれ、なければ使えるものから好みの順に。"""
    if chosen:
        return chosen
    return next((m for m in PREFERRED_MODELS if m in available), available[0] if available else PREFERRED_MODELS[-1])


def prompt(text: str, language: str, style: str = "") -> str:
    notes = f"Language: {language}" + (f", read with {style}." if style else ".")
    return f"### DIRECTOR'S NOTES\n{notes}\nPace: calm and clear.\n\n### TRANSCRIPT\n{text}"


def cache_file(cache_dir: Path, text: str, *, model: str, voice: str, language: str, style: str) -> Path:
    key = hashlib.sha256("\x1f".join([model, voice, language, style, text]).encode()).hexdigest()[:32]
    return cache_dir / f"{key}.wav"


def _to_wav(raw: bytes, mime: str) -> bytes:
    """Gemini の音声を WAV にする（WAV ならそのまま、16 bit PCM なら見出しを付ける）。"""
    if raw[:4] == b"RIFF":
        return raw
    rate = 24000
    for part in mime.split(";"):
        if part.strip().startswith("rate="):
            rate = int(part.strip()[5:])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(raw)
    return buf.getvalue()


def _error(code: int, body: str, model: str) -> LLMError:
    if code == 503:
        return LLMBusyError(_t("err.busy", code=code, model=model))
    if code == 429:
        return LLMError(_t("err.rate_limit"))
    if code == 404:
        return LLMError(_t("err.model_not_found", model=model))
    if code in (401, 403) or "API key not valid" in body:
        return LLMError(_t("err.auth"))
    return LLMError(_t("err.api", code=code, msg=body[:300]))


def synthesize(text: str, *, api_key: str, model: str, voice: str, language: str, style: str = "",
               timeout: float = 90.0) -> bytes:
    """1 文の音声（WAV）を作る。Raises: LLMError"""
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt(text, language, style)}]}],
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}},
    }).encode()
    waits = list(_BUSY_WAITS)
    while True:
        req = urllib.request.Request(API.format(model=model), data=body,
                                     headers={"x-goog-api-key": api_key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            err = _error(e.code, e.read().decode("utf-8", "replace"), model)
            if isinstance(err, LLMBusyError) and waits:
                time.sleep(waits.pop(0))
                continue
            raise err from e
        except TimeoutError as e:
            raise LLMError(_t("err.timeout", s=f"{timeout:.0f}")) from e
        except urllib.error.URLError as e:
            raise LLMError(_t("err.connect", url="generativelanguage.googleapis.com")) from e
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData")
            if inline and inline.get("data"):
                return _to_wav(base64.b64decode(inline["data"]), inline.get("mimeType", ""))
    raise LLMError(_t("err.no_audio"))


def cached(cache_dir: Path, text: str, **kw) -> bytes | None:
    f = cache_file(cache_dir, text, **kw)
    return f.read_bytes() if f.exists() else None


def make(cache_dir: Path, text: str, *, api_key: str, **kw) -> bytes:
    """保存した音声があればそれを、なければ作って保存する。Raises: LLMError"""
    f = cache_file(cache_dir, text, **kw)
    if f.exists():
        return f.read_bytes()
    wav = synthesize(text, api_key=api_key, **kw)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(wav)
    return wav

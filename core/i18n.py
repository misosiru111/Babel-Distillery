"""画面の文言（locales/{code}.yaml）と、いまの表示言語。

    t("words.search")              → 表示言語の文言（無ければ英語、それも無ければキーそのもの）
    t("read.chars", n=120)         → 「{n}」などの差し込みは str.format で埋める

表示言語はプロフィールの ui_language（初回は初期設定で選ぶ）。新しい表示言語を足すには
locales/ にファイルを置き、UI_LANGUAGES に加える。
"""

from __future__ import annotations

import contextvars
from functools import lru_cache
from pathlib import Path

import yaml

LOCALE_DIR = Path(__file__).resolve().parent.parent / "locales"
UI_LANGUAGES = {"en": "English", "ja": "日本語"}
FALLBACK = "en"

_current: contextvars.ContextVar[str] = contextvars.ContextVar("ui_language")
_last = FALLBACK  # コールバックなど、スクリプトの実行の外で呼ばれたとき用


def _flatten(node: object, prefix: str, out: dict[str, str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            _flatten(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif node is not None:
        out[prefix] = str(node)


@lru_cache(maxsize=8)
def _load(path: str, mtime: float) -> dict[str, str]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out: dict[str, str] = {}
    _flatten(data, "", out)
    return out


def strings(code: str) -> dict[str, str]:
    p = LOCALE_DIR / f"{code}.yaml"
    if not p.is_file():
        return {}
    return _load(str(p), p.stat().st_mtime)


def set_language(code: str) -> str:
    global _last
    code = code if code in UI_LANGUAGES else FALLBACK
    _current.set(code)
    _last = code
    return code


def language() -> str:
    return _current.get(_last)


def t(key: str, **kw: object) -> str:
    s = strings(language()).get(key)
    if s is None:
        s = strings(FALLBACK).get(key, key)
    if kw:
        try:
            return s.format(**kw)
        except (KeyError, IndexError, ValueError):
            return s
    return s


def has(key: str) -> bool:
    return key in strings(language()) or key in strings(FALLBACK)


def guess_ui(locale: str | None) -> str:
    """ブラウザのロケール（例: ja-JP）から表示言語の初期値を選ぶ。"""
    code = (locale or "").split("-")[0].lower()
    return code if code in UI_LANGUAGES else FALLBACK


def label(kind: str, key: str, fallback: str) -> str:
    """設定ファイル由来の名前（列・役割など）を表示言語で。訳が無ければ設定ファイルの名前のまま。"""
    return strings(language()).get(f"{kind}.{key}", fallback)

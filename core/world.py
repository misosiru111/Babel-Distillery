"""ホーム画面の世界地図: 国ごとの白さ（その国の人と話が通じる割合）と、地図に渡すデータ。

- 話者の割合は Unicode CLDR の territoryInfo（第二言語として使う人も含むので、合計は 100% を超える）。
- 国の生の値   raw = 1 − Π(1 − 話者の割合 × 到達度)   … その国でランダムに選んだ人と通じる確率
- 国の白さ   score = raw ÷ (すべての言語を踏破したときの raw)
  主な言語を 1 つ踏破すれば、ほぼ全員が話す国（日本・オランダなど）は真っ白になる。
  多言語の国（インド・スイスなど）は、地図データにある言語をすべて踏破して真っ白になる。
- 世界の値 = Σ 人口 × raw ÷ Σ 人口（世界人口のうち、話が通じる人の割合）
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from core import i18n
from core.config_loader import PROJECT_ROOT
from core.i18n import t as _t
from core.mastery import STAGES, LangMastery

WORLD_DIR = PROJECT_ROOT / "data" / "world"
TOOLTIP_ROWS = 5


@lru_cache(maxsize=8)
def _load(path: str, mtime: int) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_json(name: str) -> dict:
    p = WORLD_DIR / name
    return _load(str(p), p.stat().st_mtime_ns)


def load_world() -> tuple[dict, dict]:
    """(dots.json, territories.json)。"""
    return load_json("dots.json"), load_json("territories.json")


@dataclass
class CountryScore:
    code: str
    name: str
    pop: int
    raw: float  # 話が通じる人の割合（0〜1）
    cap: float  # すべての言語を踏破したときの raw
    langs: list[tuple[str, float]] = field(default_factory=list)  # (言語コード, 話者の割合 %)

    @property
    def score(self) -> float:
        return self.raw / self.cap if self.cap > 0 else 0.0


def country_scores(territories: dict, levels: dict[str, float]) -> dict[str, CountryScore]:
    """levels: 言語コード（CLDR / 登録簿の code）→ 到達度 0〜1。"""
    out = {}
    for code, t in territories["territories"].items():
        miss, miss_all = 1.0, 1.0
        for lc, pct in t["langs"]:
            s = min(1.0, max(0.0, pct / 100))
            miss *= 1 - s * levels.get(lc, 0.0)
            miss_all *= 1 - s
        out[code] = CountryScore(code=code, name=t["name"], pop=int(t["pop"]), raw=1 - miss, cap=1 - miss_all,
                                 langs=[(lc, pct) for lc, pct in t["langs"]])
    return out


def world_reach(scores: dict[str, CountryScore]) -> tuple[float, int, int]:
    """(割合, 話が通じる人の数, 世界人口)。"""
    total = sum(c.pop for c in scores.values())
    reached = sum(c.pop * c.raw for c in scores.values())
    return (reached / total if total else 0.0), round(reached), total


def code_levels(ms: dict[str, LangMastery]) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in ms.values():
        if m.level > 0:
            out[m.code] = max(out.get(m.code, 0.0), m.level)
    return out


def people(n: float) -> str:
    """人数を表示言語の単位で（1.2億人 / 120M）。"""
    n = float(n)
    if i18n.language() == "ja":
        if n >= 1e8:
            return f"{f'{n / 1e8:.1f}'.rstrip('0').rstrip('.')}億人"
        if n >= 1e4:
            return f"{n / 1e4:.0f}万人"
        return f"{n:.0f}人"
    for unit, v in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if n >= v:
            return f"{f'{n / v:.1f}'.rstrip('0').rstrip('.')}{unit}"
    return f"{n:.0f}"


def percent(x: float) -> str:
    """0.952 → 95%、0.0123 → 1.2%、0.004 → 0.4%、0.0004 → 0.1%未満（<0.1%）。"""
    p = x * 100
    if 0 < p < 0.1:
        return _t("map.under_01")
    if p >= 99.95 or p == 0:
        return f"{p:.0f}%"
    if p >= 10:
        return f"{p:.0f}%"
    if p >= 1:
        return f"{p:.1f}%"
    return f"{p:.2g}%"


def local_names() -> tuple[dict[str, str], dict[str, str]]:
    """(国名, 言語名) を表示言語で。data/world/names.{表示言語}.json が無ければ日本語の名前。"""
    _, terr = load_world()
    p = WORLD_DIR / f"names.{i18n.language()}.json"
    if i18n.language() != "ja" and p.exists():
        d = load_json(p.name)
        return d.get("territories", {}), {**terr["languages"], **d.get("languages", {})}
    return {c: t["name"] for c, t in terr["territories"].items()}, terr["languages"]


def home_country(territories: dict, code: str) -> str:
    """その言語の話者がいちばん多い国（地図の演出の起点）。"""
    best, where = 0.0, ""
    for c, t in territories["territories"].items():
        for lc, pct in t["langs"]:
            if lc == code and t["pop"] * pct > best:
                best, where = t["pop"] * pct, c
    return where


def map_payload(ms: dict[str, LangMastery], primary_code: str) -> dict:
    """地図コンポーネントに渡すデータ。"""
    dots, terr = load_world()
    by_code = {m.code: m for m in ms.values()}
    scores = country_scores(terr, code_levels(ms))
    countries_n, names = local_names()
    countries = {}
    for code, c in scores.items():
        named = [(lc, pct) for lc, pct in c.langs if lc in names or lc in by_code]
        rows = []
        for lc, pct in named[:TOOLTIP_ROWS]:
            m = by_code.get(lc)
            rows.append([m.name if m else names[lc], percent(pct / 100), round(m.level * STAGES, 3) if m else 0,
                         m.status() if m else _t("stage.none")])
        countries[code] = {
            "n": countries_n.get(code, c.name), "w": round(c.score, 4), "r": percent(c.score),
            "pop": people(c.pop), "reach": people(c.pop * c.raw),
            "rows": rows, "more": len(c.langs) - len(rows),
        }
    share, reached, total = world_reach(scores)
    return {
        "dots": {k: dots.get(k, []) for k in ("cols", "rows", "codes", "runs", "tiny")},
        "borders": load_json("borders.json")["borders"] if (WORLD_DIR / "borders.json").exists() else [],
        "countries": countries,
        "reach": percent(share), "reached": people(reached), "total": people(total),
        "origin": home_country(terr, primary_code),
    }

"""ホーム画面の世界地図のデータ（data/world/*.json）を作る。

    python tools/build_world_data.py <作業フォルダー>

作業フォルダーに元データが無ければダウンロードする。
    ne_50m_admin_0_countries.geojson  Natural Earth 1:50m Admin 0 – Countries（パブリックドメイン）
    territoryInfo.json                Unicode CLDR: 国・地域ごとの人口と言語の使用率（Unicode License v3）
    ja_territories.json / ja_languages.json / en_languages.json  Unicode CLDR: 国名・言語名（日本語名が無い言語は英語名）

出力:
    data/world/dots.json         点描地図。Equal Earth 図法の六角格子に並べた陸地の点と、点ごとの国
    data/world/territories.json  国ごとの日本語名・人口・言語の使用率（%）と、言語の日本語名
"""

from __future__ import annotations

import json
import math
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "world"

SOURCES = {
    "ne_50m_admin_0_countries.geojson":
        "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson",
    "territoryInfo.json":
        "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-core/supplemental/territoryInfo.json",
    "ja_territories.json":
        "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-localenames-full/main/ja/territories.json",
    "ja_languages.json":
        "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-localenames-full/main/ja/languages.json",
    "en_languages.json":
        "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-localenames-full/main/en/languages.json",
}

COLS = 360            # 横の点の数（赤道上）
LAT_TOP, LAT_BOTTOM = 84.0, -56.0   # 南極は描かない
# Natural Earth で ISO コードが -99 の地物
NE_FALLBACK = {"SOL": "SO", "CYN": "CY", "KAS": "IN"}
SKIP = {"AQ"}
# CLDR に日本語名も英語名も無い言語のうち、どこかの国で話者が 1 割を超えるもの
EXTRA_LANG_NAMES = {
    "apc": "レバント・アラビア語", "apd": "スーダン・アラビア語", "bzj": "ベリーズ・クレオール語",
    "lir": "リベリア英語", "mey": "ハッサニア語", "tts": "イサーン語", "wls": "ウォリス語",
    "wni": "ンズワニ語", "zdj": "ンガジジャ語", "toi": "トンガ語（ザンビア）", "tsj": "ツァンラ語",
    "bci": "バウレ語", "bsq": "バッサ語", "kro": "クル語", "ryu": "沖縄語",
}

# ---------------------------------------------------------------------------
# Equal Earth 図法（Šavrič, Patterson, Jenny 2018）
# ---------------------------------------------------------------------------
A1, A2, A3, A4 = 1.340264, -0.081106, 0.000893, 0.003796
M = math.sqrt(3) / 2


def project(lon: float, lat: float) -> tuple[float, float]:
    lam, phi = math.radians(lon), math.radians(lat)
    th = math.asin(M * math.sin(phi))
    t2 = th * th
    t6 = t2 * t2 * t2
    x = lam * math.cos(th) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)))
    y = th * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
    return x, y


def unproject(x: float, y: float) -> tuple[float, float] | None:
    th = y
    for _ in range(12):
        t2 = th * th
        t6 = t2 * t2 * t2
        f = th * (A1 + A2 * t2 + t6 * (A3 + A4 * t2)) - y
        fp = A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)
        d = f / fp
        th -= d
        if abs(d) < 1e-12:
            break
    t2 = th * th
    t6 = t2 * t2 * t2
    fp = A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)
    s = math.sin(th) / M
    if abs(s) > 1:
        return None
    lam = M * x * fp / math.cos(th)
    if abs(lam) > math.pi:
        return None
    return math.degrees(lam), math.degrees(math.asin(s))


# ---------------------------------------------------------------------------
# 点と多角形
# ---------------------------------------------------------------------------
def _bbox(ring):
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(rings, x, y) -> bool:
    """偶奇規則（穴も外周と同じく数える）。"""
    inside = False
    for ring in rings:
        n = len(ring)
        j = n - 1
        for i in range(n):
            xi, yi = ring[i]
            xj, yj = ring[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
    return inside


def load_countries(geo: dict) -> list[tuple[str, list[tuple[tuple, list]], tuple[float, float]]]:
    out = []
    for f in geo["features"]:
        p = f["properties"]
        code = p.get("ISO_A2_EH") if p.get("ISO_A2_EH") not in (None, "-99") else p.get("ISO_A2")
        if not code or code == "-99":
            code = NE_FALLBACK.get(p.get("ADM0_A3"), "")
        if not code or code in SKIP:
            continue
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        parts = [(_bbox(poly[0]), poly) for poly in polys]
        out.append((code, parts, (float(p.get("LABEL_X") or 0), float(p.get("LABEL_Y") or 0))))
    return out


def build_dots(countries) -> dict:
    xmax = project(180, 0)[0]
    s = 2 * xmax / COLS
    rs = s * math.sqrt(3) / 2
    y_top, y_bot = project(0, LAT_TOP)[1], project(0, LAT_BOTTOM)[1]
    rows = int((y_top - y_bot) / rs) + 1
    codes: list[str] = []
    idx_of: dict[str, int] = {}
    grid: dict[tuple[int, int], int] = {}
    # 10° 四方のバケツに多角形を振り分けておき、点ごとに近くの多角形だけ調べる
    buckets: dict[tuple[int, int], list] = {}
    for code, parts, _ in countries:
        for (x0, y0, x1, y1), poly in parts:
            for bx in range(int(math.floor(x0 / 10)), int(math.floor(x1 / 10)) + 1):
                for by in range(int(math.floor(y0 / 10)), int(math.floor(y1 / 10)) + 1):
                    buckets.setdefault((bx, by), []).append((code, (x0, y0, x1, y1), poly))
    for r in range(rows):
        y = y_top - r * rs
        for c in range(COLS):
            x = -xmax + (c + 0.5 + (r % 2) * 0.5) * s
            ll = unproject(x, y)
            if ll is None:
                continue
            lon, lat = ll
            for code, (x0, y0, x1, y1), poly in buckets.get((math.floor(lon / 10), math.floor(lat / 10)), ()):
                if x0 <= lon <= x1 and y0 <= lat <= y1 and _inside(poly, lon, lat):
                    if code not in idx_of:
                        idx_of[code] = len(codes)
                        codes.append(code)
                    grid[(r, c)] = idx_of[code]
                    break
        if r % 20 == 0:
            print(f"  row {r}/{rows}", flush=True)

    # 点が 1 つも無い小さな国（バチカン、シンガポールなど）は、代表点に最も近い格子に置く
    have = set(grid.values())
    placed: set[tuple[int, int]] = set()
    tiny: list[int] = []
    for code, _, (lx, ly) in countries:
        if code in idx_of and idx_of[code] in have:
            continue
        if not (LAT_BOTTOM < ly < LAT_TOP):
            continue
        x, y = project(lx, ly)
        r0 = round((y_top - y) / rs)
        best = None
        for r in range(r0 - 2, r0 + 3):
            for c in range(COLS):
                cx = -xmax + (c + 0.5 + (r % 2) * 0.5) * s
                if abs(cx - x) > 3 * s or (r, c) in placed or not 0 <= r < rows:
                    continue
                d = (cx - x) ** 2 + (y_top - r * rs - y) ** 2
                if best is None or d < best[0]:
                    best = (d, r, c)
        if best:
            if code not in idx_of:
                idx_of[code] = len(codes)
                codes.append(code)
            grid[(best[1], best[2])] = idx_of[code]
            placed.add((best[1], best[2]))
            tiny.append(idx_of[code])

    # 行ごとのランレングス: [行, 列, 長さ, 国] の並び
    runs: list[int] = []
    for r in range(rows):
        c = 0
        while c < COLS:
            k = grid.get((r, c))
            if k is None:
                c += 1
                continue
            n = 1
            while grid.get((r, c + n)) == k:
                n += 1
            runs += [r, c, n, k]
            c += n
    return {
        "projection": "Equal Earth", "cols": COLS, "rows": rows,
        "lat_top": LAT_TOP, "lat_bottom": LAT_BOTTOM,
        "codes": codes, "runs": runs, "dots": len(grid),
        "tiny": sorted(set(tiny)),  # 代表点に 1 つだけ置いた小さな国（カーソルの判定では周りの国を優先）
    }


# ---------------------------------------------------------------------------
# CLDR
# ---------------------------------------------------------------------------
def build_territories(ti: dict, ja_terr: dict, ja_lang: dict, en_lang: dict, codes: list[str]) -> dict:
    terr_names = ja_terr["main"]["ja"]["localeDisplayNames"]["territories"]
    lang_names = {**EXTRA_LANG_NAMES, **en_lang["main"]["en"]["localeDisplayNames"]["languages"],
                  **ja_lang["main"]["ja"]["localeDisplayNames"]["languages"]}
    info = ti["supplemental"]["territoryInfo"]
    out, used = {}, set()
    for code in codes:
        t = info.get(code) or {}
        langs: dict[str, float] = {}
        for lc, v in (t.get("languagePopulation") or {}).items():
            base = lc.split("_")[0]
            try:
                pct = float(v.get("_populationPercent", 0))
            except (TypeError, ValueError):
                continue
            if pct > 0:
                langs[base] = max(langs.get(base, 0.0), pct)
        rows = sorted(langs.items(), key=lambda kv: -kv[1])
        used.update(lc for lc, _ in rows)
        out[code] = {
            "name": terr_names.get(f"{code}-alt-short") or terr_names.get(code) or code,
            "pop": int(float(t.get("_population", 0) or 0)),
            "langs": [[lc, round(p, 4)] for lc, p in rows],
        }
    return {
        "source": "Unicode CLDR (territoryInfo, ja localeDisplayNames) — Unicode License v3",
        "territories": out,
        # 名前の無い言語は載せない（画面では「ほか n 言語」にまとめる）
        "languages": {lc: lang_names[lc] for lc in sorted(used) if lc in lang_names},
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    work = Path(argv[1])
    work.mkdir(parents=True, exist_ok=True)
    for name, url in SOURCES.items():
        if not (work / name).exists():
            print(f"download {url}")
            urllib.request.urlretrieve(url, work / name)  # noqa: S310 — 固定の URL のみ
    load = lambda n: json.loads((work / n).read_text(encoding="utf-8"))  # noqa: E731
    countries = load_countries(load("ne_50m_admin_0_countries.geojson"))
    dots = build_dots(countries)
    terr = build_territories(load("territoryInfo.json"), load("ja_territories.json"),
                             load("ja_languages.json"), load("en_languages.json"), dots["codes"])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dots["source"] = "Natural Earth 1:50m Admin 0 – Countries (public domain), Equal Earth projection"
    (OUT_DIR / "dots.json").write_text(json.dumps(dots, separators=(",", ":")), encoding="utf-8")
    (OUT_DIR / "territories.json").write_text(
        json.dumps(terr, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{dots['dots']} dots · {len(dots['codes'])} countries · {len(terr['languages'])} languages")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

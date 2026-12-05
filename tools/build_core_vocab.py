"""コア語彙リスト（data/core_vocab/{言語}.tsv）を作る。

ホーム画面の地図で「その言語を踏破した」と判定するための、頻度順の基本語のリスト。
元データはライセンスに従って帰属表示を TSV の先頭に書く。

    python tools/build_core_vocab.py latin   <DCC の Latin Core Vocabulary ページの HTML>
    python tools/build_core_vocab.py english <NGSL_12_stats.csv>

元データ:
    latin   https://dcc.dickinson.edu/latin-core-list1
            Dickinson College Commentaries, Latin Core Vocabulary（Christopher Francese ほか）CC BY-SA
    english https://www.newgeneralservicelist.com/new-general-service-list  （NGSL_12_stats.csv）
            New General Service List 1.2（Browne, C., Culligan, B., Phillips, J.）CC BY-SA 4.0

出力（タブ区切り）: rank, headword（元の見出し）, lemmas（照合に使う綴り。| 区切り）, pos
"""

from __future__ import annotations

import csv
import html
import re
import sys
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "core_vocab"

HEADERS = {
    "latin": [
        "Latin Core Vocabulary — Dickinson College Commentaries (Christopher Francese et al.)",
        "https://dcc.dickinson.edu/latin-core-list1",
        "License: CC BY-SA (Dickinson College Commentaries publishes its content under Creative Commons BY-SA)",
        "Derived for Babel-Distillery: headwords, frequency ranks and parts of speech only (definitions omitted).",
    ],
    "english": [
        "New General Service List 1.2 — Browne, C., Culligan, B., and Phillips, J.",
        "https://www.newgeneralservicelist.com/new-general-service-list",
        "License: CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)",
        "Derived for Babel-Distillery: lemmas and SFI ranks only.",
    ],
}

# 語形変化しない品詞は、見出しの別綴り（ā ab abs、ex, ē、nam or namque）をすべて照合に使う
_INDECL = ("Preposition", "Adverb", "Conjunction", "Interjection", "Adjective: Indeclinable")
_ENCLITICS = {"que", "ne", "ve"}  # 前接辞。辞書形は -que のようにハイフン付きでも書かれる


def latin_lemmas(headword: str, pos: str) -> list[str]:
    enclitic = "enclitic" in headword
    hw = re.sub(r"\([^)]*\)", " ", headword)
    out: list[str] = []
    for seg in hw.split(";"):
        seg = seg.strip().rstrip(":")
        if not seg:
            continue
        if pos.startswith(_INDECL):
            toks = re.split(r"\s*(?:,|/|\bor\b|\s)\s*", seg)
        else:
            toks = [re.split(r"[\s,/]+", seg)[0]]
        for t in toks:
            t = t.strip(" ,:.")
            if t.endswith("-") and len(t) > 1:  # 「plērus- plēra- plērumque」→ plērusque
                t = t[:-1] + "que"
            if not t or t.startswith("-") and len(toks) > 1 and not enclitic:
                continue
            out.append(t)
            if enclitic or t.startswith("-") or (t in _ENCLITICS and len(toks) == 1):
                out.append("-" + t.lstrip("-"))
                out.append(t.lstrip("-"))
    return list(dict.fromkeys(x for x in out if x))


def build_latin(src: Path) -> list[tuple[int, str, list[str], str]]:
    text = src.read_text(encoding="utf-8")
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if len(cells) < 5 or not cells[4].isdigit():
            continue
        headword, pos, rank = re.sub(r"\s+", " ", cells[0]), cells[2], int(cells[4])
        lemmas = latin_lemmas(headword, pos)
        if lemmas:
            rows.append((rank, headword, lemmas, pos))
    return sorted(rows, key=lambda r: r[0])


def build_english(src: Path) -> list[tuple[int, str, list[str], str]]:
    rows = []
    with src.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            lemma = (r.get("Lemma") or "").strip()
            try:
                rank = int(float(r.get("SFI Rank") or 0))
            except ValueError:
                continue
            if lemma and rank:
                rows.append((rank, lemma, [lemma], ""))
    return sorted(rows, key=lambda r: r[0])


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in HEADERS:
        print(__doc__)
        return 2
    lang, src = argv[1], Path(argv[2])
    rows = build_latin(src) if lang == "latin" else build_english(src)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{lang}.tsv"
    lines = [f"# {h}" for h in HEADERS[lang]] + ["rank\theadword\tlemmas\tpos"]
    lines += [f"{rank}\t{hw}\t{'|'.join(lem)}\t{pos}" for rank, hw, lem, pos in rows]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{out}: {len(rows)} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

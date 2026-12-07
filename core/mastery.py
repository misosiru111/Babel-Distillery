"""やり込み度: 言語ごとの到達度（コア語彙の図鑑）と、近い言語からの橋渡し。

- 各言語のコア語彙リスト（data/core_vocab/{言語}.tsv。よく使われる順の基本語）を「図鑑」にする。
  数えるのは、確認テストで両方向（学習言語→主言語、主言語→学習言語）とも正解した語と、「既知」にした語。
- 段階は倍々に区切る: N/16、N/8、N/4、N/2、N 語で段階 1〜5。リストが全部そろうと段階 5（踏破）。
- 到達度 = 段階の進み具合 ÷ 5（0〜1）。主言語は 1。プロフィールで自己申告した段階も下限として使う。
- 橋渡し: 近い言語（類似度 0.5 以上）の到達度 × 類似度 × 0.3（上限 0.2 = 1 段階分）を、
  まだ届いていない部分に上乗せする。ラテン語を学ぶと、イタリア語・スペイン語などの国も少し明るくなる。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from core.config_loader import PROJECT_ROOT, LanguageConfig
from core.i18n import t as _t
from core.learner import Profile, Registry
from core.quiz import DIRECTIONS, Quiz, blank_id
from core.vocab import WordInfo, fold, lemma_head

STAGES = 5
BRIDGE_RATE = 0.3
BRIDGE_CAP = 1 / STAGES
BRIDGE_MIN_SIM = 0.5  # これより遠い言語からは橋渡ししない（同じ語族というだけでは効かない）


# ---------------------------------------------------------------------------
# コア語彙リスト
# ---------------------------------------------------------------------------
@dataclass
class CoreVocab:
    entries: list[list[str]]  # 見出しごとの照合キー（よく使われる順）
    index: dict[str, int]  # 照合キー → 見出しの番号
    source: str = ""  # 出典（TSV の先頭のコメント）

    @property
    def size(self) -> int:
        return len(self.entries)


def _key(lemma: str, equivalents: tuple) -> str:
    """vocab.word_key と同じ照合キー。"""
    k = fold(lemma_head(lemma), equivalents)
    return k if any(ch.isalpha() for ch in k) else ""


@lru_cache(maxsize=16)
def _load_core(path: str, mtime: int, equivalents: tuple) -> CoreVocab:
    entries: list[list[str]] = []
    index: dict[str, int] = {}
    source = ""
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            source = source or line.lstrip("# ").strip()
            continue
        cols = line.split("\t")
        if len(cols) < 3 or not cols[0].strip().isdigit():
            continue
        keys = [k for k in dict.fromkeys(_key(x, equivalents) for x in cols[2].split("|")) if k]
        if not keys:
            continue
        # 同じ綴りの見出し（前置詞と接続詞の cum など）は 1 つにまとめる
        hit = next((index[k] for k in keys if k in index), None)
        if hit is None:
            hit = len(entries)
            entries.append([])
        for k in keys:
            if k not in index:
                index[k] = hit
                entries[hit].append(k)
    return CoreVocab(entries=entries, index=index, source=source)


def load_core_vocab(lang: LanguageConfig) -> CoreVocab | None:
    if not lang.core_vocab:
        return None
    path = Path(lang.core_vocab)
    path = path if path.is_absolute() else PROJECT_ROOT / path
    if not path.is_file():
        return None
    return _load_core(str(path), path.stat().st_mtime_ns, tuple(tuple(p) for p in lang.answer_equivalents))


# ---------------------------------------------------------------------------
# 段階
# ---------------------------------------------------------------------------
def thresholds(n: int) -> list[float]:
    """段階 0〜5 に必要な語数（倍々）。"""
    return [0.0] + [n / 2 ** (STAGES - k) for k in range(1, STAGES + 1)]


def progress(count: int, n: int) -> float:
    """段階の進み具合（0〜5、段階の途中は按分）。"""
    if n <= 0 or count <= 0:
        return 0.0
    if count >= n:
        return float(STAGES)
    t = thresholds(n)
    for k in range(STAGES):
        if count < t[k + 1]:
            return k + (count - t[k]) / (t[k + 1] - t[k])
    return float(STAGES)


def next_goal(count: int, n: int) -> int | None:
    """次の段階に必要な語数（踏破済みなら None）。"""
    if n <= 0 or count >= n:
        return None
    t = thresholds(n)
    k = min(int(progress(count, n)), STAGES - 1)
    return math.ceil(t[k + 1])


# ---------------------------------------------------------------------------
# 確認テストの結果
# ---------------------------------------------------------------------------
def passed_directions(quizzes: list[Quiz]) -> dict[str, set[str]]:
    """語の照合キー → 単語問題で正解した方向（記録した受験のどれか 1 回でも正解なら可）。"""
    out: dict[str, set[str]] = {}
    for q in quizzes:
        key_of = dict(zip(q.words, q.word_keys))
        for a in q.attempts:
            part = q.part(a.direction)
            if not part:
                continue
            for it in part.items:
                if it.kind != "word" or it.word not in key_of:
                    continue
                bid = blank_id(it, 1)
                if a.marks.get(bid) == "ok" or bid in a.judged:
                    out.setdefault(key_of[it.word], set()).add(a.direction)
    return out


def confirmed_words(index: dict[str, WordInfo], quizzes: list[Quiz]) -> tuple[set[str], set[str]]:
    """(確認済みの語, 片方向だけ正解した語)。確認済み = 両方向で正解 または 既知として登録。"""
    passed = passed_directions(quizzes)
    both = {k for k, d in passed.items() if len(d) >= len(DIRECTIONS) and k in index}
    known = {k for k, w in index.items() if w.status == "known"}
    done = both | known
    one = {k for k, d in passed.items() if k in index and k not in done}
    return done, one


# ---------------------------------------------------------------------------
# 言語ごとの到達度
# ---------------------------------------------------------------------------
@dataclass
class LangMastery:
    key: str
    name: str
    code: str
    primary: bool = False
    configured: bool = False  # 言語の YAML がある（アプリで学べる）
    core_size: int = 0
    core_source: str = ""
    confirmed: int = 0  # コア語彙のうち確認済み
    confirmed_other: int = 0  # コア語彙以外で確認済み
    one_way: int = 0  # 片方向だけ正解（コア語彙）
    learning: int = 0  # 登録したがまだ確認済みでない語（コア語彙）
    declared: int | None = None  # 自己申告の段階（0〜5）
    bridge: float = 0.0  # 近い言語からの上乗せ（0〜BRIDGE_CAP）
    bridge_from: str = ""
    known_level: str = ""  # プロフィールのレベルの説明

    @property
    def measured(self) -> float:
        return progress(self.confirmed, self.core_size) / STAGES if self.core_size else 0.0

    @property
    def own(self) -> float:
        """その言語自体の到達度（橋渡しを除く）。"""
        if self.primary:
            return 1.0
        return max(self.measured, (self.declared or 0) / STAGES)

    @property
    def level(self) -> float:
        """地図に使う到達度（橋渡しを含む）。"""
        own = self.own
        return min(1.0, own + (1 - own) * self.bridge)

    @property
    def stage(self) -> int:
        return min(STAGES, int(self.own * STAGES + 1e-9))

    @property
    def by_declared(self) -> bool:
        return not self.primary and self.declared is not None and self.declared / STAGES > self.measured

    @property
    def next_goal(self) -> int | None:
        """表示している段階の次の段階に必要な確認済みの語数（踏破済み・リストなしは None）。"""
        if not self.core_size or self.stage >= STAGES:
            return None
        return max(math.ceil(thresholds(self.core_size)[self.stage + 1]), self.confirmed + 1)

    def status(self) -> str:
        """地図のツールチップに出す一言。"""
        if self.primary:
            return _t("stage.native")
        if self.own > 0:
            s = _t("stage.n", n=self.stage)
            if self.by_declared:
                s += _t("stage.declared")
            elif self.core_size:
                s += f" · {self.confirmed}/{self.core_size}"
            return s
        if self.bridge > 0:
            return _t("stage.bridge", src=self.bridge_from, n=f"{self.bridge * STAGES:.1f}")
        return _t("stage.none")


def language_mastery(
    key: str, *, registry: Registry, profile: Profile, lang: LanguageConfig | None = None,
    index: dict[str, WordInfo] | None = None, quizzes: list[Quiz] | None = None,
) -> LangMastery:
    info = registry.info(key)
    known = next((k for k in profile.known if k.language == key), None)
    m = LangMastery(key=key, name=info.name, code=info.code, primary=key == profile.primary,
                    configured=lang is not None, declared=known.stage if known else None,
                    known_level=known.level if known else "")
    core = load_core_vocab(lang) if lang else None
    if core:
        m.core_size, m.core_source = core.size, core.source
    if lang is None or index is None:
        return m
    done, one = confirmed_words(index, quizzes or [])
    if core:
        hit = {core.index[k] for k in done if k in core.index}
        m.confirmed = len(hit)
        m.confirmed_other = sum(1 for k in done if k not in core.index)
        m.one_way = len({core.index[k] for k in one if k in core.index} - hit)
        m.learning = len({core.index[k] for k, w in index.items()
                          if k in core.index and w.status == "learning"} - hit)
    else:
        m.confirmed_other = len(done)
    return m


def apply_bridges(ms: dict[str, LangMastery], registry: Registry) -> None:
    """近い言語の到達度を、まだ届いていない部分に上乗せする（その言語自体の到達度は変えない）。"""
    for t in ms.values():
        best, src = 0.0, ""
        for s in ms.values():
            if s.key == t.key or s.own <= 0:
                continue
            sim, _ = registry.similarity(t.key, s.key)
            if sim < BRIDGE_MIN_SIM:
                continue
            b = min(BRIDGE_CAP, BRIDGE_RATE * sim * s.own)
            if b > best + 1e-9:
                best, src = b, s.name
        t.bridge, t.bridge_from = round(best, 4), src


def all_mastery(
    *, registry: Registry, profile: Profile, languages: dict[str, LanguageConfig],
    states: dict[str, tuple[dict[str, WordInfo], list[Quiz]]],
) -> dict[str, LangMastery]:
    """登録簿の言語・アプリで学べる言語・プロフィールの言語すべての到達度。

    states: 言語キー → (単語の索引, 確認テストの一覧)。学習データが無い言語は省いてよい。
    """
    keys = list(dict.fromkeys([profile.primary, *registry.languages, *languages,
                               *(k.language for k in profile.known)]))
    ms = {}
    for k in keys:
        idx, qs = states.get(k, ({}, []))
        ms[k] = language_mastery(k, registry=registry, profile=profile, lang=languages.get(k),
                                 index=idx if k in states else None, quizzes=qs)
    apply_bridges(ms, registry)
    return ms

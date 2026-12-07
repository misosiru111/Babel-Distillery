"""確認テスト: 新出単語がたまるごとに作る、主訳の言語との相互訳の記述式テスト。

1 回のテスト = 対象の語（既定 10 語）について 2 方向（学習言語→主言語、主言語→学習言語）。
各方向に「単語 10 問」＋「既知の語でできた短文の穴埋め 5 問」。

- 作成: LLM が出題と許容解（表記ゆれ・言い換え）を作る → 学習データ（core/store.py）に保存
- 採点: アプリが正規化して許容解と照合（長音記号・大文字小文字・かなの種類・送り仮名の揺れ等）。
        照合できなかった解答は「惜しい」の判定や、LLM による再判定・自己判定で救済できる
- 記録: 受験結果を学習データに追記（間違えた問題は「誤答集」に並ぶ）
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import re
import unicodedata
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from core.config_loader import LanguageConfig, Settings
from core.i18n import t as _t
from core.llm_analyzer import LLMError, LLMSettings, call_structured
from core.vocab import WordInfo, fold, untested

if TYPE_CHECKING:
    from core.store import Store

Direction = Literal["to_primary", "to_target"]
DIRECTIONS: tuple[Direction, Direction] = ("to_primary", "to_target")


# ---------------------------------------------------------------------------
# 保存形式
# ---------------------------------------------------------------------------
class Blank(BaseModel):
    answer: str
    accept: list[str] = Field(default_factory=list)
    hint: str = ""
    cue: str = ""  # 文の問題: 出題する文（prompt）のうち、この空欄に当たる部分（下線と番号を付けて見せる）


class Item(BaseModel):
    id: str  # w1 … / s1 …
    kind: Literal["word", "sentence"]
    prompt: str  # 単語: 見出し / 手がかり、文: 出題する文
    template: str = ""  # 文: 空欄を {1} {2} … にした訳文
    blanks: list[Blank]
    word: str = ""  # 単語問題の対象語（辞書形）
    targets: list[str] = Field(default_factory=list)  # 文の空欄に入る対象語（辞書形）
    gloss: str = ""  # 文の問題: 知らないかもしれない語の意味（ヒントを開いたときだけ見せる）


class Part(BaseModel):
    direction: Direction
    items: list[Item]

    @property
    def total(self) -> int:
        return sum(len(it.blanks) for it in self.items)


class Attempt(BaseModel):
    direction: Direction
    at: str
    answers: dict[str, str]
    marks: dict[str, str]  # 空欄 id → ok | near | ng
    judged: dict[str, str] = Field(default_factory=dict)  # 空欄 id → self | ai（判定を正解に変えたもの）
    score: int
    total: int


class Quiz(BaseModel):
    id: str  # 例: 確認テスト 001
    number: int
    language: str
    primary: str
    created: str
    labels: dict[str, str]  # 方向 → 表示名（例: 羅→和）
    words: list[str]
    word_keys: list[str]
    word_stems: list[str]  # 以前の版の単語ノート名（いまは辞書形と同じ）
    parts: list[Part]
    attempts: list[Attempt] = Field(default_factory=list)

    def part(self, direction: str) -> Part | None:
        return next((p for p in self.parts if p.direction == direction), None)

    def last_attempt(self, direction: str) -> Attempt | None:
        return next((a for a in reversed(self.attempts) if a.direction == direction), None)


def blank_id(item: Item, n: int) -> str:
    return f"{item.id}.{n}"


def shown_alternatives(b: Blank, limit: int = 4) -> list[str]:
    """表示用の別解（正解と同じもの・区切り記号で並べただけのものは除く）。"""
    seen = {norm_answer(b.answer)}
    out = []
    for a in b.accept:
        n = norm_answer(a)
        if n and n not in seen and not _SPLIT.search(a):
            seen.add(n)
            out.append(a)
    return out[:limit]


# ---------------------------------------------------------------------------
# LLM に作らせる形
# ---------------------------------------------------------------------------
class GenWord(BaseModel):
    lemma: str = Field(description="対象語の辞書形（与えられたものをそのまま）")
    entry: str = Field(description="学習言語→主言語の単語問題で見せる見出し")
    meaning: str = Field(description="代表的な意味（主言語）。辞書的で覚えやすいもの")
    meaning_accept: list[str] = Field(default_factory=list, description="意味として正解にする別の答え")
    cue: str = Field(description="主言語→学習言語の単語問題で見せる手がかり（意味＋品詞など）")
    lemma_accept: list[str] = Field(default_factory=list, description="辞書形として正解にする別の書き方")


class GenBlank(BaseModel):
    cue: str = Field(description="source のうち、この空欄に当たる部分（source から一字一句そのまま抜き出す）")
    answer: str = Field(description="空欄の正解")
    accept: list[str] = Field(default_factory=list, description="正解にする別の答え")
    hint: str = Field(default="", description="ヒント（文法情報など）。不要なら空文字")


class GenSentence(BaseModel):
    source: str = Field(description="出題する文の全文（訳や意味の注記は入れない）")
    template: str = Field(description="source の訳。対象語に当たる部分を {1} {2} … にしたもの（ヒントとしてだけ見せる）")
    blanks: list[GenBlank] = Field(description="{1} {2} … の順の空欄")
    targets: list[str] = Field(default_factory=list, description="空欄にした対象語の辞書形（空欄の順）")
    gloss: str = Field(default="", description="知らないかもしれない語の意味（「語＝意味」を「、」区切り）。なければ空文字")


class GenQuiz(BaseModel):
    words: list[GenWord]
    to_primary: list[GenSentence] = Field(
        description="学習言語→主言語の文の問題。source は学習言語の文、template と answer は主言語")
    to_target: list[GenSentence] = Field(
        description="主言語→学習言語の文の問題。source は主言語の文（学習言語の文は入れない）、template と answer は学習言語")


def _system_prompt(lang: LanguageConfig, primary: str, n_words: int, n_sent: int, native_en: str = "") -> str:
    entry = lang.dictionary_entry.strip() or "その言語の辞書の見出しの慣習に従う。"
    tl = lang.display_name.rsplit("—", 1)[-1].strip() or lang.display_name  # 「Latina — ラテン語」→「ラテン語」
    return f"""あなたは{lang.display_name}の教師です。{primary}を母語とする初学者のために、新しく覚えた単語の確認テストを作ります。
テストは記述式で、学習者が自分で答えを書きます。採点はアプリが正解と許容解（accept）との照合で行うため、
正解として認めるべき別の答えを accept に十分に入れてください。長音記号などの発音区別符号の有無、大文字・小文字、
ひらがな・カタカナの違い、空白や句読点の違いはアプリが自動で同一視するので accept に入れる必要はありません。

## 単語問題（words）
- 与えられた {n_words} 語すべてについて、与えられた順に 1 つずつ作る。lemma は与えられたものをそのまま入れる。
- entry: 学習言語→{primary}の問題で見せる見出し。書き方: {entry}
- meaning: その語の代表的な意味（{primary}）。文脈上の訳ではなく辞書的で、覚えやすい短いもの。
- meaning_accept: 意味として正解にする別の答えを 3〜8 個（漢字とかなの書き分け、送り仮名の違い、
  よく使われる同義の言い換え、動詞なら辞書形以外の自然な言い方など）。意味が違うものは入れない。
- cue: {primary}→学習言語の問題で見せる手がかり。意味に品詞などを添え、答えが 1 語に絞れるようにする。
- lemma_accept: 辞書形として正解にする別の書き方（綴りの異形など）。なければ空配列。

## 文の問題（to_primary と to_target を各 {n_sent} 文）
学習者には source の文（今回の語に当たる部分 blanks[].cue に下線と番号）と、template（訳文の枠。同じ番号の空欄）を見せ、
空欄の部分を訳させる。hint と gloss は、学習者がヒントを開いたときだけ表示する。
source にも、template の空欄以外の部分にも、答えが書かれていないようにする。
- 学習者がすでに知っている語（known_words）と今回の語を中心に、4〜10 語程度の短い文を作る。それ以外の語はごく基本的なものに限る。
- source には訳・意味・読みなどの注記（括弧書きなど）を入れない。学習者が知らないかもしれない語の意味は gloss に書く。
- 今回の語がそれぞれの方向でなるべく 1 回ずつ問われるようにする（1 文に 1〜3 個）。
- 学習者が出会った文（context）を参考にしてよいが、そのまま写さず語順や語形を少し変える。
- blanks[].cue: source のうち、その空欄に当たる部分を source から一字一句そのまま抜き出す（互いに重ならないように）。
- source に答え（blanks[].answer）を書かない。答えが source に書かれている空欄は、アプリが問題から外す。
- to_primary（{tl}→{primary}）: source は{tl}の文で、cue はその中の今回の語（文中の語形のまま）。
  template はその{primary}訳で、今回の語に当たる部分だけを {{1}} {{2}} … にする。blanks[].answer はその部分の{primary}訳、
  accept は別の自然な訳し方。
- to_target（{primary}→{tl}）: source は必ず{primary}の文にする（{tl}の文を source に入れない）。
  cue はその中の、今回の語に当たる{primary}の語句。template はその{tl}訳で、今回の語を文中で必要な形
  （活用・曲用した形）のまま {{1}} {{2}} … にする。blanks[].answer はその{tl}の語形。
  accept は他にも文法的に正しい語形があれば。hint には文法情報（例: 命令法・2人称単数、複数・対格）だけを書き、辞書形や意味は書かない。
- source と template は同じ内容の正確な訳どうしにする。時制・人称・数・格もずれないようにする。
  句読点はそれぞれの言語の書き方にする（訳文の枠に元の言語の句読点を持ち込まない）。
- 各文の中で、空欄の番号は source の中での cue の並び（左から）の順に 1 から振り、template の {{n}} と blanks をそれに合わせる。
  targets には空欄の対象語の辞書形を空欄の順に入れる。
- 出題の文・訳はどちらも文法的に正しく自然なものにする。""" + (
        f"""

## Output language
- Write entry notes, meanings, cues, translations and hints in {native_en} ({primary}). Keep words of the language being learned as they are."""
        if native_en and native_en != "Japanese" else "")


def _user_prompt(batch: list[WordInfo], known: list[str]) -> str:
    words = [
        {"lemma": w.lemma, "pos": w.pos, "meaning_in_context": w.meaning,
         "context": w.occurrences[:500]}
        for w in batch
    ]
    return (
        "今回の語（words）と、学習者がすでに知っている語（known_words）です。確認テストを作ってください。\n\n"
        + json.dumps({"words": words, "known_words": known}, ensure_ascii=False, indent=1)
    )


# ---------------------------------------------------------------------------
# 作成
# ---------------------------------------------------------------------------
_SPLIT = re.compile(r"[、,，;；/／]")


def _variants(text: str) -> list[str]:
    """「摘む、摘み取る」→ [全体, 摘む, 摘み取る]。"""
    parts = [p.strip() for p in _SPLIT.split(text or "") if p.strip()]
    return list(dict.fromkeys([text.strip(), *parts])) if text.strip() else []


def _words(s: str, eq: list[list[str]] | tuple = ()) -> str:
    """答えが文に書かれているかを調べるための形: 語を空白 1 つで区切り、前後にも空白を付ける。"""
    s = fold(unicodedata.normalize("NFKC", s or ""), eq)
    s = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)  # カタカナ → ひらがな
    return " " + " ".join(re.findall(r"\w+", s)) + " "


def shows_answer(source: str, answer: str, eq: list[list[str]] | tuple = ()) -> bool:
    """出題する文（source）に答えがそのまま書かれている（括弧書きの注記も含む）。

    ラテン文字などは語の単位で、かな・漢字は部分一致で調べる。
    """
    a = _words(answer, eq)
    if not a.strip():
        return False
    src = _words(source, eq)
    return (a.strip() in src.replace(" ", "")) if _is_ja(a) else (a in src)


def _clean_sentence(g: GenSentence, idx: int, eq: list[list[str]] | tuple = ()) -> Item | None:
    """{n} と blanks の対応を整える。対応がとれなければ None。

    - 答え（や許容解）が出題する文や訳文の枠の空欄以外の部分に書かれている空欄は問わない（訳文の枠には答えを埋めておく）。
      和文の問題に学習言語の文が入ってしまった、出題の文に訳の注記を付けてしまった、などを防ぐ。
    - 下線（cue）がすべて見つかれば、番号を出題する文の中の並び（左から）に振り直す。
    """
    source = g.source.strip()
    found = [int(m) for m in re.findall(r"\{(\d+)\}", g.template)]
    order = [k for k in dict.fromkeys(found) if 1 <= k <= len(g.blanks)]
    if not order or not source:
        return None
    gb = {k: g.blanks[k - 1] for k in order}
    if any(not gb[k].answer.strip() for k in order):
        return None
    # 答えが見えてしまう空欄を外す（出題する文と、訳文の枠の空欄以外の部分）。
    # 外した空欄は訳文の枠に答えを埋めるので、それで見えるようになる空欄も外す
    def leaks(k: int, shown: str) -> bool:
        for a in [gb[k].answer, *gb[k].accept]:
            if not a.strip():
                continue
            if shows_answer(source, a, eq):
                return True
            # 訳文の枠は答えと同じ言語なので、かな・漢字 1 字の答えは別の語の一部と区別できない
            if shows_answer(shown, a, eq) and not (_is_ja(a) and len(_words(a, eq).strip()) < 2):
                return True
        return False

    keep = list(order)
    while True:
        shown = re.sub(r"\{(\d+)\}", lambda m: gb[int(m.group(1))].answer
                       if int(m.group(1)) in gb and int(m.group(1)) not in keep else " ", g.template)
        nxt = [k for k in keep if not leaks(k, shown)]
        if nxt == keep:
            break
        keep = nxt
    if not keep:
        return None
    spans = cue_spans(source, [gb[k].cue.strip() for k in keep])
    if spans is not None:
        keep = [k for _, k in sorted(zip((a for a, _ in spans), keep))]
    renum = {old: new for new, old in enumerate(keep, 1)}

    def blank(m: re.Match) -> str:
        k = int(m.group(1))
        return f"{{{renum[k]}}}" if k in renum else gb[k].answer.strip() if k in gb else "…"

    template = re.sub(r"\{(\d+)\}", blank, g.template)
    blanks = [Blank(answer=gb[k].answer.strip(), accept=[a for a in gb[k].accept if a.strip()],
                    hint=gb[k].hint.strip(), cue=gb[k].cue.strip() if spans is not None else "") for k in keep]
    targets = [g.targets[k - 1] for k in keep if k - 1 < len(g.targets)]
    return Item(id=f"s{idx}", kind="sentence", prompt=source, template=template, blanks=blanks,
                targets=targets, gloss=_clean_gloss(g.gloss, blanks, eq))


def _clean_gloss(gloss: str, blanks: list[Blank], eq: list[list[str]] | tuple = ()) -> str:
    """語の意味の補足から、空欄の答えや下線の語そのものの意味を書いてしまったものを外す。"""
    out = []
    for entry in re.split(r"[、,，;；]", gloss or ""):
        entry = entry.strip()
        if not entry:
            continue
        head = re.split(r"[＝=:：]", entry, maxsplit=1)[0]
        if any(shows_answer(entry, a, eq) for b in blanks for a in [b.answer, *b.accept] if a.strip()):
            continue
        if any(b.cue and _words(b.cue, eq).strip() == _words(head, eq).strip() for b in blanks):
            continue
        out.append(entry)
    return "、".join(out)


def cue_spans(prompt: str, cues: list[str]) -> list[tuple[int, int]] | None:
    """各空欄の手がかり（cue）の、出題する文の中での位置（重ならないように前から探す）。

    どれか 1 つでも見つからなければ None（以前の版のテストなど。訳文の枠を見せて出題する）。
    """
    if not cues or any(not c for c in cues):
        return None
    taken: list[tuple[int, int]] = []
    pos = 0
    for c in cues:
        at = prompt.find(c, pos)
        if at < 0:  # 訳文の語順で並んでいることもあるので、重ならない位置を最初から探し直す
            at = next((i for i in _finds(prompt, c) if all(i + len(c) <= a or i >= b for a, b in taken)), -1)
        if at < 0:
            return None
        taken.append((at, at + len(c)))
        pos = at + len(c)
    return taken


def _finds(s: str, sub: str):
    i = s.find(sub)
    while i >= 0:
        yield i
        i = s.find(sub, i + 1)


def build_quiz(
    gen: GenQuiz, batch: list[WordInfo], *, number: int, lang: LanguageConfig, primary: str,
    labels: dict[str, str], now: dt.datetime | None = None,
) -> Quiz:
    now = now or dt.datetime.now()
    by_key = {fold(g.lemma, lang.answer_equivalents): g for g in gen.words}
    same_order = len(gen.words) == len(batch)  # 綴りが変わっていても、数が合っていれば順番で対応させる
    to_p: list[Item] = []
    to_t: list[Item] = []
    for i, w in enumerate(batch, 1):
        g = by_key.get(w.key) or (gen.words[i - 1] if same_order else None)
        meaning = (g.meaning if g else "") or w.meaning
        to_p.append(Item(
            id=f"w{i}", kind="word", word=w.lemma, prompt=(g.entry if g else "") or w.lemma,
            blanks=[Blank(answer=meaning, accept=list(dict.fromkeys(
                [*(g.meaning_accept if g else []), *_variants(w.meaning)])))],
        ))
        to_t.append(Item(
            id=f"w{i}", kind="word", word=w.lemma, prompt=(g.cue if g else "") or meaning,
            blanks=[Blank(answer=w.lemma, accept=list(dict.fromkeys(g.lemma_accept if g else [])))],
        ))
    for j, s in enumerate(gen.to_primary, 1):
        it = _clean_sentence(s, j, lang.answer_equivalents)
        if it:
            to_p.append(it)
    for j, s in enumerate(gen.to_target, 1):
        it = _clean_sentence(s, j, lang.answer_equivalents)
        if it:
            to_t.append(it)
    return Quiz(
        id=f"確認テスト {number:03d}", number=number, language=lang.language_name, primary=primary,
        created=now.isoformat(timespec="seconds"), labels=labels,
        words=[w.lemma for w in batch], word_keys=[w.key for w in batch], word_stems=[w.stem for w in batch],
        parts=[Part(direction="to_primary", items=to_p), Part(direction="to_target", items=to_t)],
    )


def generate_quiz(
    batch: list[WordInfo], known: list[str], *, number: int, lang: LanguageConfig, primary: str,
    labels: dict[str, str], s: LLMSettings, n_sentences: int = 5, native_en: str = "",
) -> Quiz:
    """LLM で確認テストを作る。Raises: LLMError"""
    if not batch:
        raise LLMError(_t("err.no_quiz_words"))
    gen, _ = call_structured(
        _system_prompt(lang, primary, len(batch), n_sentences, native_en), _user_prompt(batch, known), GenQuiz, s,
        name="quiz", too_long=_t("err.too_long_quiz"),
    )
    assert isinstance(gen, GenQuiz)
    return build_quiz(gen, batch, number=number, lang=lang, primary=primary, labels=labels)


def create_due_quizzes(
    store: "Store", settings: Settings, lang: LanguageConfig, *, primary: str, labels: dict[str, str],
    s: LLMSettings, limit: int = 3, native_en: str = "",
) -> list[Quiz]:
    """未テストの学習中の語が batch_size 以上たまっていれば、その分の確認テストを作って保存する。

    Raises: LLMError / StoreError（それまでに作ったテストは保存済み）
    """
    index = store.load_words(lang)
    quizzes = store.list_quizzes(lang.language_name)
    pending = untested(index, tested_keys(quizzes))
    size = settings.quiz_batch_size
    made: list[Quiz] = []
    while len(pending) >= size and len(made) < limit:
        batch, pending = pending[:size], pending[size:]
        in_batch = {w.key for w in batch}
        known = [w.lemma for w in sorted(index.values(), key=lambda w: -w.no) if w.key not in in_batch][:300]
        quiz = generate_quiz(batch, known, number=next_number(quizzes + made), lang=lang, primary=primary,
                             labels=labels, s=s, n_sentences=settings.quiz_sentences, native_en=native_en)
        store.save_quiz(quiz)
        made.append(quiz)
    return made


def remake_quiz(
    store: "Store", settings: Settings, lang: LanguageConfig, quiz: Quiz, *, primary: str, labels: dict[str, str],
    s: LLMSettings, native_en: str = "",
) -> Quiz:
    """同じ語で確認テストを作り直し、同じ番号で置き換える（そのテストの受験記録は消える）。

    作成に失敗したら何も変えない。Raises: LLMError / StoreError
    """
    index = store.load_words(lang)
    batch = [index[k] for k in dict.fromkeys(quiz.word_keys) if k in index]
    if not batch:
        raise LLMError(_t("err.no_quiz_words"))
    in_batch = {w.key for w in batch}
    known = [w.lemma for w in sorted(index.values(), key=lambda w: -w.no) if w.key not in in_batch][:300]
    new = generate_quiz(batch, known, number=quiz.number, lang=lang, primary=primary, labels=labels, s=s,
                        n_sentences=settings.quiz_sentences, native_en=native_en)
    store.replace_quiz(quiz, new)
    return new


def tested_keys(quizzes: list[Quiz]) -> set[str]:
    return {k for q in quizzes for k in q.word_keys}


def next_number(quizzes: list[Quiz]) -> int:
    return max((q.number for q in quizzes), default=0) + 1


def blank_marks(template: str) -> str:
    """表示用: {1} → ［1］"""
    return re.sub(r"\{(\d+)\}", lambda m: f"［{m.group(1)}］", template)


def fill_template(template: str, values: dict[int, str]) -> str:
    return re.sub(r"\{(\d+)\}", lambda m: values.get(int(m.group(1)), m.group(0)), template)


# ---------------------------------------------------------------------------
# 誤答集
# ---------------------------------------------------------------------------
def missed(quiz: Quiz, attempt: Attempt) -> list[dict]:
    """その受験で正解にならなかった空欄（自己判定・AI 判定で正解にしたものは除く）。"""
    part = quiz.part(attempt.direction)
    out: list[dict] = []
    if not part:
        return out
    for it in part.items:
        for n, b in enumerate(it.blanks, 1):
            bid = blank_id(it, n)
            if attempt.marks.get(bid) == "ok" or bid in attempt.judged:
                continue
            word = it.word if it.kind == "word" else (it.targets[n - 1] if n - 1 < len(it.targets) else "")
            out.append({
                "quiz": quiz.id, "number": quiz.number, "direction": attempt.direction,
                "label": quiz.labels.get(attempt.direction, attempt.direction), "at": attempt.at,
                "kind": it.kind, "word": word, "prompt": it.prompt,
                "context": blank_marks(it.template) if it.kind == "sentence" else "", "blank": n,
                "answer": attempt.answers.get(bid, ""), "correct": b.answer, "mark": attempt.marks.get(bid, "ng"),
                "item": it, "quiz_obj": quiz,
            })
    return out


def mistakes(quizzes: list[Quiz]) -> list[dict]:
    """すべての受験の誤答（新しい順）。"""
    out = [m for q in quizzes for a in q.attempts for m in missed(q, a)]
    return sorted(out, key=lambda m: m["at"], reverse=True)


# ---------------------------------------------------------------------------
# 採点
# ---------------------------------------------------------------------------
_PAREN = re.compile(r"[（(][^）)]*[）)]")
# 日本語の答えの末尾に付いていても意味が変わらないもの（「摘む」と「摘むこと」など）
_JA_TAILS = ("こと", "もの", "です", "である", "だ", "を", "が", "は", "に", "で", "と", "の", "も")


def norm_answer(s: str, equivalents: list[list[str]] | tuple = ()) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = _PAREN.sub("", s)  # 括弧書きの補足は無視
    s = fold(s, equivalents)
    s = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)  # カタカナ → ひらがな
    return "".join(c for c in s if unicodedata.category(c)[0] in "LN")


def _is_ja(s: str) -> bool:
    return any("぀" <= c <= "ヿ" or "一" <= c <= "鿿" for c in s)


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def candidates(b: Blank, equivalents=()) -> list[str]:
    out = []
    for v in [b.answer, *b.accept]:
        for x in _variants(v):
            n = norm_answer(x, equivalents)
            if n and n not in out:
                out.append(n)
    return out


def mark(answer: str, b: Blank, equivalents=()) -> str:
    """ok（正解・表記ゆれ）| near（惜しい: 綴りや送り仮名の小さな違い）| ng"""
    u = norm_answer(answer, equivalents)
    cands = candidates(b, equivalents)
    if not u or not cands:
        return "ng"
    if u in cands:
        return "ok"
    if _is_ja(u) or any(_is_ja(c) for c in cands):
        for c in cands:
            if len(c) >= 2 and u.startswith(c) and u[len(c):] in _JA_TAILS:
                return "ok"
        best = max(difflib.SequenceMatcher(None, u, c).ratio() for c in cands)
        return "near" if best >= 0.6 else "ng"
    d = min(_lev(u, c) for c in cands)
    return "near" if len(u) >= 3 and d <= (1 if len(u) < 8 else 2) else "ng"


def grade(part: Part, answers: dict[str, str], equivalents=()) -> dict[str, str]:
    return {blank_id(it, n): mark(answers.get(blank_id(it, n), ""), b, equivalents)
            for it in part.items for n, b in enumerate(it.blanks, 1)}


def score(part: Part, marks: dict[str, str], judged: dict[str, str]) -> int:
    return sum(1 for it in part.items for n, _ in enumerate(it.blanks, 1)
               if marks.get(blank_id(it, n)) == "ok" or blank_id(it, n) in judged)


# ---------------------------------------------------------------------------
# LLM による再判定（照合できなかった解答だけ）
# ---------------------------------------------------------------------------
class Verdict(BaseModel):
    id: str
    correct: bool
    comment: str = Field(default="", description="判定の理由（日本語で 1 文）")


class Verdicts(BaseModel):
    items: list[Verdict]


def ai_judge(
    quiz: Quiz, part: Part, answers: dict[str, str], ids: list[str], lang: LanguageConfig, s: LLMSettings,
    native: tuple[str, str] = ("日本語", "Japanese"),
) -> dict[str, Verdict]:
    """Raises: LLMError"""
    rows = []
    for it in part.items:
        for n, b in enumerate(it.blanks, 1):
            bid = blank_id(it, n)
            if bid not in ids:
                continue
            rows.append({
                "id": bid,
                "question": it.prompt if it.kind == "word" else (
                    f"{it.prompt}（「{b.cue}」の部分）→ {blank_marks(it.template)} の ［{n}］" if b.cue
                    else f"{it.prompt} → {blank_marks(it.template)} の ［{n}］"),
                "expected": b.answer, "also_accepted": b.accept, "answer": answers.get(bid, ""),
            })
    if not rows:
        return {}
    direction = quiz.labels.get(part.direction, part.direction)
    system = (
        f"あなたは{lang.display_name}の語学テストの採点者です（{direction}）。学習者の解答（answer）が正解と言えるかを判定します。\n"
        "- 意味・語形が正解（expected / also_accepted）と同じなら正解。表記ゆれ（漢字とかな、送り仮名、長音記号の有無、"
        "大文字小文字）や、意味の変わらない言い換えは正解にする。\n"
        "- 意味が違う、または語形（格・数・人称・時制・法など）が違うものは不正解。\n"
        f"- comment には判定の理由を{native[0]}で 1 文（不正解なら何が違うか）。すべての id について 1 つずつ返す。\n"
        f"- Write each comment in {native[1]}."
    )
    out, _ = call_structured(system, json.dumps(rows, ensure_ascii=False, indent=1), Verdicts, s,
                             name="verdicts", effort="low")
    assert isinstance(out, Verdicts)
    return {v.id: v for v in out.items if v.id in ids}


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")

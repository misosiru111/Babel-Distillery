"""学習データの保存先（SQLite の 1 ファイル）。

- texts            解析して保存した文章（原文・訳・解析結果）。用例の出典になる
- words            単語（言語ごとに辞書形の正規化キーで 1 件）。状態は learning | known
- occurrences      単語の出会い（語形・文法・意味・その文と訳・出典）
- forms            語形変化の記録（辞書形・語形・文法情報・変化の型）。「文法」画面の変化表に並ぶ
- roots / root_words  語根（言語共通）と、それを含む語
- grammar_examples 文法事項の用例（目次の見出し item に振り分ける。"" は未分類）
- grammar_memos    文法の見出しごとの自分のメモ
- quizzes / attempts  確認テストと受験記録

接続は操作ごとに開いて閉じる（Streamlit の再実行はスレッドが変わるため）。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from core.config_loader import CONFIG_DIR, LanguageConfig, Settings
from core.llm_analyzer import AnalysisResult, root_key
from core.quiz import Attempt, Quiz
from core.i18n import t as _t
from core.vocab import WordEntry, WordInfo, token_lemma, word_key

PROJECT_DIR = CONFIG_DIR.parent
SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS texts (
  id INTEGER PRIMARY KEY, lang TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL,
  translation TEXT NOT NULL DEFAULT '', subs TEXT NOT NULL DEFAULT '[]', result TEXT,
  created TEXT NOT NULL, origin TEXT NOT NULL DEFAULT 'app');
CREATE INDEX IF NOT EXISTS texts_lang ON texts (lang, title);
CREATE TABLE IF NOT EXISTS words (
  id INTEGER PRIMARY KEY, lang TEXT NOT NULL, key TEXT NOT NULL, lemma TEXT NOT NULL,
  no INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'learning', pos TEXT NOT NULL DEFAULT '',
  meaning TEXT NOT NULL DEFAULT '', added TEXT NOT NULL DEFAULT '', memo TEXT NOT NULL DEFAULT '',
  UNIQUE (lang, key));
CREATE TABLE IF NOT EXISTS occurrences (
  id INTEGER PRIMARY KEY, word_id INTEGER NOT NULL REFERENCES words (id) ON DELETE CASCADE,
  text_id INTEGER REFERENCES texts (id) ON DELETE SET NULL, title TEXT NOT NULL DEFAULT '',
  surface TEXT NOT NULL DEFAULT '', grammar TEXT NOT NULL DEFAULT '', meaning TEXT NOT NULL DEFAULT '',
  sentence TEXT NOT NULL DEFAULT '', translation TEXT NOT NULL DEFAULT '', added TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS occ_word ON occurrences (word_id);
CREATE TABLE IF NOT EXISTS forms (
  id INTEGER PRIMARY KEY, lang TEXT NOT NULL, lemma TEXT NOT NULL, surface TEXT NOT NULL,
  grammar TEXT NOT NULL DEFAULT '', paradigm TEXT NOT NULL DEFAULT '', n INTEGER NOT NULL DEFAULT 1,
  title TEXT NOT NULL DEFAULT '', UNIQUE (lang, lemma, surface, grammar));
CREATE TABLE IF NOT EXISTS roots (
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, root TEXT NOT NULL, meaning TEXT NOT NULL DEFAULT '',
  origin TEXT NOT NULL DEFAULT '', cognates TEXT NOT NULL DEFAULT '[]', langs TEXT NOT NULL DEFAULT '[]',
  memo TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS root_words (
  root_id INTEGER NOT NULL REFERENCES roots (id) ON DELETE CASCADE, lang TEXT NOT NULL, lemma TEXT NOT NULL,
  word_key TEXT NOT NULL DEFAULT '', meaning TEXT NOT NULL DEFAULT '', surfaces TEXT NOT NULL DEFAULT '[]',
  title TEXT NOT NULL DEFAULT '', PRIMARY KEY (root_id, lang, lemma));
CREATE TABLE IF NOT EXISTS grammar_examples (
  id INTEGER PRIMARY KEY, lang TEXT NOT NULL, item TEXT NOT NULL DEFAULT '', topic TEXT NOT NULL,
  explanation TEXT NOT NULL DEFAULT '', example TEXT NOT NULL DEFAULT '',
  text_id INTEGER REFERENCES texts (id) ON DELETE SET NULL, title TEXT NOT NULL DEFAULT '',
  added TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS gram_lang ON grammar_examples (lang, item);
CREATE TABLE IF NOT EXISTS grammar_memos (
  lang TEXT NOT NULL, key TEXT NOT NULL, memo TEXT NOT NULL DEFAULT '', PRIMARY KEY (lang, key));
CREATE TABLE IF NOT EXISTS quizzes (
  lang TEXT NOT NULL, id TEXT NOT NULL, number INTEGER NOT NULL, data TEXT NOT NULL, created TEXT NOT NULL,
  PRIMARY KEY (lang, id));
CREATE TABLE IF NOT EXISTS attempts (
  id INTEGER PRIMARY KEY, lang TEXT NOT NULL, quiz_id TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL,
  FOREIGN KEY (lang, quiz_id) REFERENCES quizzes (lang, id) ON DELETE CASCADE);
"""


class StoreError(Exception):
    """保存先を開けない・書き込めないなど（ユーザー向けメッセージ付き）。"""


def db_file(settings: Settings) -> Path:
    p = Path(settings.db_path).expanduser()
    return p if p.is_absolute() else PROJECT_DIR / p


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _merge(a: list, b: list) -> list:
    return list(dict.fromkeys([*a, *b]))


# ---------------------------------------------------------------------------
# 低レベルの書き込み（解析の保存と、Vault からの取り込みで共有する）
# ---------------------------------------------------------------------------
def add_text(db: sqlite3.Connection, *, lang: str, title: str, source: str, translation: str = "",
             subs: list[list[str]] | None = None, result: AnalysisResult | None = None,
             created: str = "", origin: str = "app", allow_duplicate: bool = False) -> tuple[int, bool]:
    """文章を登録する。同じ出典に同じ原文があれば、その id を返して追加しない（allow_duplicate で追加）。

    Returns: (text_id, 追加したか)
    """
    if not allow_duplicate:
        for r in db.execute("SELECT id, source FROM texts WHERE lang = ? AND title = ?", (lang, title)):
            if _norm(r["source"]) == _norm(source):
                return r["id"], False
    cur = db.execute(
        "INSERT INTO texts (lang, title, source, translation, subs, result, created, origin) VALUES (?,?,?,?,?,?,?,?)",
        (lang, title, source, translation, json.dumps(subs or [], ensure_ascii=False),
         result.model_dump_json() if result is not None else None, created or _now(), origin),
    )
    return int(cur.lastrowid), True


def upsert_word(db: sqlite3.Connection, *, lang: str, key: str, lemma: str, status: str = "learning",
                no: int = 0, pos: str = "", meaning: str = "", added: str = "", memo: str = "") -> tuple[int, bool]:
    """単語を登録する。すでにあれば空の項目だけ埋める。Returns: (word_id, 新規か)"""
    row = db.execute("SELECT id, pos, meaning, memo, no FROM words WHERE lang = ? AND key = ?", (lang, key)).fetchone()
    if row is None:
        if not no:
            no = (db.execute("SELECT COALESCE(MAX(no), 0) FROM words WHERE lang = ?", (lang,)).fetchone()[0]) + 1
        cur = db.execute(
            "INSERT INTO words (lang, key, lemma, no, status, pos, meaning, added, memo) VALUES (?,?,?,?,?,?,?,?,?)",
            (lang, key, lemma, no, status if status in ("learning", "known") else "learning", pos, meaning,
             added or dt.date.today().isoformat(), memo),
        )
        return int(cur.lastrowid), True
    db.execute(
        "UPDATE words SET pos = CASE WHEN pos = '' THEN ? ELSE pos END,"
        " meaning = CASE WHEN meaning = '' THEN ? ELSE meaning END,"
        " memo = CASE WHEN memo = '' THEN ? ELSE memo END WHERE id = ?",
        (pos, meaning, memo, row["id"]),
    )
    return int(row["id"]), False


def add_occurrence(db: sqlite3.Connection, word_id: int, *, title: str, surface: str, text_id: int | None = None,
                   grammar: str = "", meaning: str = "", sentence: str = "", translation: str = "",
                   added: str = "") -> bool:
    """単語の出会いを記録する（同じ出典・同じ語形は 1 回だけ）。"""
    if db.execute("SELECT 1 FROM occurrences WHERE word_id = ? AND title = ? AND surface = ?",
                  (word_id, title, surface)).fetchone():
        return False
    db.execute(
        "INSERT INTO occurrences (word_id, text_id, title, surface, grammar, meaning, sentence, translation, added)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (word_id, text_id, title, surface, grammar, meaning, sentence, translation,
         added or dt.date.today().isoformat()),
    )
    return True


def add_form(db: sqlite3.Connection, *, lang: str, lemma: str, surface: str, grammar: str, paradigm: str = "",
             title: str = "", count: bool = True, features: str = "") -> None:
    db.execute(
        "INSERT INTO forms (lang, lemma, surface, grammar, paradigm, n, title, features) VALUES (?,?,?,?,?,1,?,?)"
        " ON CONFLICT (lang, lemma, surface, grammar) DO UPDATE SET"
        " n = n + ?, paradigm = CASE WHEN excluded.paradigm <> '' THEN excluded.paradigm ELSE paradigm END,"
        " features = CASE WHEN excluded.features <> '' THEN excluded.features ELSE features END",
        (lang, lemma, surface, grammar, paradigm, title, features, 1 if count else 0),
    )


def upsert_root(db: sqlite3.Connection, *, root: str, lang: str, meaning: str = "", origin: str = "",
                cognates: list[str] | None = None, memo: str = "") -> int:
    k = root_key(root)
    row = db.execute("SELECT id, cognates, langs FROM roots WHERE key = ?", (k,)).fetchone()
    if row is None:
        cur = db.execute(
            "INSERT INTO roots (key, root, meaning, origin, cognates, langs, memo) VALUES (?,?,?,?,?,?,?)",
            (k, root, meaning, origin, json.dumps(cognates or [], ensure_ascii=False), json.dumps([lang]), memo),
        )
        return int(cur.lastrowid)
    cogs = _merge(json.loads(row["cognates"]), cognates or [])
    langs = _merge(json.loads(row["langs"]), [lang])
    db.execute(
        "UPDATE roots SET meaning = CASE WHEN meaning = '' THEN ? ELSE meaning END,"
        " origin = CASE WHEN origin = '' THEN ? ELSE origin END, cognates = ?, langs = ?,"
        " memo = CASE WHEN memo = '' THEN ? ELSE memo END WHERE id = ?",
        (meaning, origin, json.dumps(cogs, ensure_ascii=False), json.dumps(langs), memo, row["id"]),
    )
    return int(row["id"])


def add_root_word(db: sqlite3.Connection, root_id: int, *, lang: str, lemma: str, key: str = "", meaning: str = "",
                  surfaces: list[str] | None = None, title: str = "") -> None:
    row = db.execute("SELECT surfaces, meaning FROM root_words WHERE root_id = ? AND lang = ? AND lemma = ?",
                     (root_id, lang, lemma)).fetchone()
    if row is None:
        db.execute(
            "INSERT INTO root_words (root_id, lang, lemma, word_key, meaning, surfaces, title) VALUES (?,?,?,?,?,?,?)",
            (root_id, lang, lemma, key, meaning, json.dumps(surfaces or [], ensure_ascii=False), title),
        )
        return
    db.execute(
        "UPDATE root_words SET surfaces = ?, meaning = CASE WHEN meaning = '' THEN ? ELSE meaning END,"
        " word_key = CASE WHEN word_key = '' THEN ? ELSE word_key END WHERE root_id = ? AND lang = ? AND lemma = ?",
        (json.dumps(_merge(json.loads(row["surfaces"]), surfaces or []), ensure_ascii=False), meaning, key,
         root_id, lang, lemma),
    )


def add_grammar_example(db: sqlite3.Connection, *, lang: str, item: str, topic: str, explanation: str = "",
                        example: str = "", title: str = "", text_id: int | None = None, added: str = "") -> bool:
    """文法の用例を記録する（同じ事項・同じ用例・同じ出典は 1 回だけ）。"""
    for r in db.execute("SELECT example FROM grammar_examples WHERE lang = ? AND topic = ? AND title = ?",
                        (lang, topic, title)):
        if _norm(r["example"]) == _norm(example):
            return False
    db.execute(
        "INSERT INTO grammar_examples (lang, item, topic, explanation, example, text_id, title, added)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (lang, item, topic, explanation, example, text_id, title, added or dt.date.today().isoformat()),
    )
    return True


def append_grammar_memo(db: sqlite3.Connection, *, lang: str, key: str, text: str) -> bool:
    """文法の見出しのメモに書き足す（同じ文章がすでにあれば何もしない）。"""
    text = text.strip()
    if not text:
        return False
    row = db.execute("SELECT memo FROM grammar_memos WHERE lang = ? AND key = ?", (lang, key)).fetchone()
    if row is None:
        db.execute("INSERT INTO grammar_memos (lang, key, memo) VALUES (?,?,?)", (lang, key, text))
    elif text not in row["memo"]:
        db.execute("UPDATE grammar_memos SET memo = ? WHERE lang = ? AND key = ?",
                   ((row["memo"].rstrip() + "\n\n" + text).strip(), lang, key))
    else:
        return False
    return True


def add_quiz(db: sqlite3.Connection, quiz: Quiz) -> bool:
    """確認テストを登録する（受験記録ごと）。同じ id があれば何もしない。"""
    if db.execute("SELECT 1 FROM quizzes WHERE lang = ? AND id = ?", (quiz.language, quiz.id)).fetchone():
        return False
    body = quiz.model_copy(update={"attempts": []})
    db.execute("INSERT INTO quizzes (lang, id, number, data, created) VALUES (?,?,?,?,?)",
               (quiz.language, quiz.id, quiz.number, body.model_dump_json(), quiz.created))
    for a in quiz.attempts:
        db.execute("INSERT INTO attempts (lang, quiz_id, at, data) VALUES (?,?,?,?)",
                   (quiz.language, quiz.id, a.at, a.model_dump_json()))
    return True


# ---------------------------------------------------------------------------
# 保存の結果
# ---------------------------------------------------------------------------
@dataclass
class SaveReport:
    title: str
    text_added: bool
    words: dict[str, int] = field(default_factory=dict)  # new | known | seen | relearn → 語数
    new_words: list[str] = field(default_factory=list)
    roots: int = 0
    grammar: int = 0
    unsorted: int = 0
    forms: int = 0


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.transaction() as db:
                db.executescript(SCHEMA)
                # v2: 語形に、変化表の照合に使う文法特徴（母語によらない目次の語）を足した
                cols = {r["name"] for r in db.execute("PRAGMA table_info(forms)")}
                if "features" not in cols:
                    db.execute("ALTER TABLE forms ADD COLUMN features TEXT NOT NULL DEFAULT ''")
                db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        except (OSError, sqlite3.Error) as e:
            raise StoreError(_t("err.db_open", path=str(self.path), msg=str(e))) from e

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.transaction() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def stamp(self) -> int:
        """キャッシュの鍵（書き込みのたびに変わる）。"""
        try:
            return os.stat(self.path).st_mtime_ns
        except OSError:
            return 0

    # ------------------------------------------------------------------ 概要
    def counts(self, lang_key: str) -> dict[str, int]:
        with self.transaction() as db:
            one = lambda sql: db.execute(sql, (lang_key,)).fetchone()[0]  # noqa: E731
            return {
                "words": one("SELECT COUNT(*) FROM words WHERE lang = ?"),
                "learning": one("SELECT COUNT(*) FROM words WHERE lang = ? AND status = 'learning'"),
                "texts": one("SELECT COUNT(*) FROM texts WHERE lang = ?"),
                "grammar": one("SELECT COUNT(*) FROM grammar_examples WHERE lang = ?"),
                "quizzes": one("SELECT COUNT(*) FROM quizzes WHERE lang = ?"),
            }

    def is_empty(self) -> bool:
        with self.transaction() as db:
            return not any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("texts", "words", "quizzes"))

    # ------------------------------------------------------------------ 文章
    def titles(self, lang_key: str) -> list[str]:
        rows = self._all("SELECT title, MAX(created) AS last FROM texts WHERE lang = ? GROUP BY title ORDER BY last DESC",
                         (lang_key,))
        return [r["title"] for r in rows]

    def texts(self, lang_key: str) -> list[dict]:
        return self._all("SELECT id, title, source, translation, created, origin, result IS NOT NULL AS analyzed"
                         " FROM texts WHERE lang = ? ORDER BY created DESC, id DESC", (lang_key,))

    def get_text(self, text_id: int) -> dict | None:
        rows = self._all("SELECT * FROM texts WHERE id = ?", (text_id,))
        if not rows:
            return None
        r = rows[0]
        r["result"] = AnalysisResult.model_validate_json(r["result"]) if r["result"] else None
        r["subs"] = json.loads(r["subs"] or "[]")
        return r

    # ------------------------------------------------------------------ 単語
    def load_words(self, lang: LanguageConfig) -> dict[str, WordInfo]:
        """その言語の単語の索引（辞書形の正規化キー → WordInfo）。確認テストの出題と新出の判定に使う。"""
        lk = lang.language_name
        with self.transaction() as db:
            occ: dict[int, list[str]] = {}
            for o in db.execute(
                "SELECT o.word_id, o.surface, o.grammar, o.meaning, o.sentence, o.translation, o.title"
                " FROM occurrences o JOIN words w ON w.id = o.word_id WHERE w.lang = ? ORDER BY o.id", (lk,)
            ):
                lines = occ.setdefault(o["word_id"], [])
                if len(lines) < 6:
                    g = f"（{o['grammar']}）" if o["grammar"] else ""
                    m = f" — {o['meaning']}" if o["meaning"] else ""
                    lines.append(f"- {o['surface']}{g}{m} · {o['title']}")
                    if o["sentence"]:
                        lines.append(f"  - {o['sentence']}" + (f" — {o['translation']}" if o["translation"] else ""))
            return {
                r["key"]: WordInfo(key=r["key"], lemma=r["lemma"], stem=r["lemma"], status=r["status"], no=r["no"],
                                   meaning=r["meaning"], pos=r["pos"], added=r["added"],
                                   occurrences="\n".join(occ.get(r["id"], [])))
                for r in db.execute("SELECT * FROM words WHERE lang = ? ORDER BY no", (lk,))
            }

    def word_rows(self, lang_key: str) -> list[dict]:
        return self._all(
            "SELECT w.*, COUNT(o.id) AS seen, GROUP_CONCAT(DISTINCT o.title) AS titles,"
            " GROUP_CONCAT(o.surface, ' ') AS surfaces"
            " FROM words w LEFT JOIN occurrences o ON o.word_id = w.id WHERE w.lang = ? GROUP BY w.id ORDER BY w.no",
            (lang_key,),
        )

    def word_detail(self, lang_key: str, key: str) -> dict | None:
        with self.transaction() as db:
            w = db.execute("SELECT * FROM words WHERE lang = ? AND key = ?", (lang_key, key)).fetchone()
            if w is None:
                return None
            out = dict(w)
            out["occurrences"] = [dict(r) for r in db.execute(
                "SELECT * FROM occurrences WHERE word_id = ? ORDER BY id", (w["id"],))]
            out["forms"] = [dict(r) for r in db.execute(
                "SELECT surface, grammar, paradigm, n, features FROM forms WHERE lang = ? AND lemma = ? ORDER BY n DESC, surface",
                (lang_key, w["lemma"]))]
            out["roots"] = []
            for r in db.execute(
                "SELECT r.root, r.meaning, r.origin, r.cognates FROM roots r JOIN root_words rw ON rw.root_id = r.id"
                " WHERE rw.lang = ? AND (rw.word_key = ? OR rw.lemma = ?) GROUP BY r.id ORDER BY r.root",
                (lang_key, key, w["lemma"]),
            ):
                d = dict(r)
                d["cognates"] = json.loads(d["cognates"])
                d["family"] = [x["lemma"] for x in db.execute(
                    "SELECT rw.lemma FROM root_words rw JOIN roots r ON r.id = rw.root_id"
                    " WHERE r.root = ? AND rw.lang = ? AND rw.lemma <> ? ORDER BY rw.lemma",
                    (r["root"], lang_key, w["lemma"]))]
                out["roots"].append(d)
            return out

    def word_roots(self, lang_key: str) -> dict[str, list[str]]:
        """単語キー（または辞書形）→ 語根の一覧（絞り込み用）。"""
        out: dict[str, list[str]] = {}
        for r in self._all("SELECT rw.word_key, rw.lemma, r.root FROM root_words rw JOIN roots r ON r.id = rw.root_id"
                           " WHERE rw.lang = ?", (lang_key,)):
            for k in {r["word_key"], r["lemma"]} - {""}:
                out.setdefault(k, []).append(r["root"])
        return out

    def update_word(self, lang_key: str, key: str, *, status: str | None = None, memo: str | None = None,
                    meaning: str | None = None) -> None:
        sets, args = [], []
        if status in ("learning", "known"):
            sets.append("status = ?"); args.append(status)  # noqa: E702
        if memo is not None:
            sets.append("memo = ?"); args.append(memo)  # noqa: E702
        if meaning is not None:
            sets.append("meaning = ?"); args.append(meaning)  # noqa: E702
        if sets:
            with self.transaction() as db:
                db.execute(f"UPDATE words SET {', '.join(sets)} WHERE lang = ? AND key = ?", (*args, lang_key, key))

    # ------------------------------------------------------------------ 文法
    def grammar_examples(self, lang_key: str) -> list[dict]:
        return self._all("SELECT * FROM grammar_examples WHERE lang = ? ORDER BY id", (lang_key,))

    def set_example_item(self, example_id: int, item: str) -> None:
        with self.transaction() as db:
            db.execute("UPDATE grammar_examples SET item = ? WHERE id = ?", (item, example_id))

    def forms(self, lang_key: str) -> list[dict]:
        return self._all("SELECT lemma, surface, grammar, paradigm, n, title, features FROM forms WHERE lang = ?",
                         (lang_key,))

    def grammar_memo(self, lang_key: str, key: str) -> str:
        rows = self._all("SELECT memo FROM grammar_memos WHERE lang = ? AND key = ?", (lang_key, key))
        return rows[0]["memo"] if rows else ""

    def set_grammar_memo(self, lang_key: str, key: str, memo: str) -> None:
        with self.transaction() as db:
            db.execute("INSERT INTO grammar_memos (lang, key, memo) VALUES (?,?,?)"
                       " ON CONFLICT (lang, key) DO UPDATE SET memo = excluded.memo", (lang_key, key, memo))

    # ------------------------------------------------------------------ 確認テスト
    def list_quizzes(self, lang_key: str) -> list[Quiz]:
        with self.transaction() as db:
            attempts: dict[str, list[Attempt]] = {}
            for a in db.execute("SELECT quiz_id, data FROM attempts WHERE lang = ? ORDER BY id", (lang_key,)):
                attempts.setdefault(a["quiz_id"], []).append(Attempt.model_validate_json(a["data"]))
            out = []
            for q in db.execute("SELECT id, data FROM quizzes WHERE lang = ? ORDER BY number", (lang_key,)):
                quiz = Quiz.model_validate_json(q["data"])
                quiz.attempts = attempts.get(q["id"], [])
                out.append(quiz)
            return out

    def save_quiz(self, quiz: Quiz) -> None:
        with self.transaction() as db:
            if not add_quiz(db, quiz):
                raise StoreError(_t("err.quiz_exists", n=quiz.number))

    def replace_quiz(self, old: Quiz, new: Quiz) -> None:
        """確認テストを作り直したものに置き換える（古いテストの受験記録も消す）。1 つのトランザクション。"""
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM quizzes WHERE lang = ? AND id = ?", (old.language, old.id)).fetchone():
                raise StoreError(_t("err.quiz_missing", n=old.number))
            db.execute("DELETE FROM attempts WHERE lang = ? AND quiz_id = ?", (old.language, old.id))
            db.execute("DELETE FROM quizzes WHERE lang = ? AND id = ?", (old.language, old.id))
            if not add_quiz(db, new):
                raise StoreError(_t("err.quiz_exists", n=new.number))

    def record_attempt(self, quiz: Quiz, attempt: Attempt) -> None:
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM quizzes WHERE lang = ? AND id = ?", (quiz.language, quiz.id)).fetchone():
                raise StoreError(_t("err.quiz_missing", n=quiz.number))
            db.execute("INSERT INTO attempts (lang, quiz_id, at, data) VALUES (?,?,?,?)",
                       (quiz.language, quiz.id, attempt.at, attempt.model_dump_json()))
            quiz.attempts = [Attempt.model_validate_json(a["data"]) for a in db.execute(
                "SELECT data FROM attempts WHERE lang = ? AND quiz_id = ? ORDER BY id", (quiz.language, quiz.id))]

    # ------------------------------------------------------------------ 解析の保存
    def save_analysis(
        self, *, lang: LanguageConfig, title: str, source: str, result: AnalysisResult, entries: list[WordEntry],
        sub_labels: dict[str, str] | None = None, allow_duplicate: bool = False,
    ) -> SaveReport:
        """解析結果を 1 つのトランザクションで保存する（途中で失敗したら何も残らない）。"""
        lk = lang.language_name
        title = title.strip()
        if not title:
            raise StoreError(_t("err.no_title"))
        today = dt.date.today().isoformat()
        subs = [[(sub_labels or {}).get(t.language, t.language), t.text] for t in result.sub_translations]
        try:
            with self.transaction() as db:
                text_id, added = add_text(db, lang=lk, title=title, source=source, translation=result.translation,
                                          subs=subs, result=result, allow_duplicate=allow_duplicate)
                rep = SaveReport(title=title, text_added=added)

                # 単語と、その出会い
                for e in entries:
                    if e.action in ("new", "known"):
                        wid, created = upsert_word(db, lang=lk, key=e.key, lemma=e.lemma, no=e.no,
                                                   status="learning" if e.action == "new" else "known",
                                                   pos=e.pos, meaning=e.meaning, added=today)
                        if not created and e.action == "new":
                            continue  # 解析後に別のタブなどで登録済み
                        if e.action == "new":
                            rep.new_words.append(e.lemma)
                    else:
                        row = db.execute("SELECT id, status FROM words WHERE lang = ? AND key = ?", (lk, e.key)).fetchone()
                        if row is None:
                            continue
                        wid = row["id"]
                        if e.action == "relearn" and row["status"] == "known":
                            db.execute("UPDATE words SET status = 'learning' WHERE id = ?", (wid,))
                    sent, tr = e.contexts[0] if e.contexts else ("", "")
                    fresh = add_occurrence(db, wid, title=title, surface=", ".join(e.surfaces) or e.lemma,
                                           text_id=text_id, grammar=e.grammar, meaning=e.meaning,
                                           sentence=sent, translation=tr, added=today)
                    if fresh or e.action in ("new", "known", "relearn"):
                        rep.words[e.action] = rep.words.get(e.action, 0) + 1

                # 語形変化（すべての語）
                for t in result.tokens:
                    surf = t.cells.get(lang.surface_column, "").strip()
                    lemma = token_lemma(t.cells, lang)
                    if surf and lemma:
                        add_form(db, lang=lk, lemma=lemma, surface=surf,
                                 grammar=t.cells.get(lang.grammar_column or "", "").strip() if lang.grammar_column else "",
                                 paradigm=t.paradigm, title=title, count=added, features="・".join(t.features))
                        rep.forms += 1

                # 語根
                meaning_col = lang.meaning_column or ""
                for r in result.roots:
                    rid = upsert_root(db, root=r.root, lang=lk, meaning=r.meaning, origin=r.origin, cognates=r.cognates)
                    rep.roots += 1
                    by_lemma: dict[str, list[str]] = {}
                    meaning_of: dict[str, str] = {}
                    for t in result.tokens:
                        if r.root in t.roots:
                            lm = token_lemma(t.cells, lang)
                            s = t.cells.get(lang.surface_column, "").strip()
                            by_lemma.setdefault(lm, [])
                            if s and s not in by_lemma[lm]:
                                by_lemma[lm].append(s)
                            meaning_of.setdefault(lm, t.cells.get(meaning_col, "") if meaning_col else "")
                    for lm in r.derived_words:
                        by_lemma.setdefault(token_lemma({lang.lemma_column: lm}, lang) or lm, [])
                    for lm, surfs in by_lemma.items():
                        if lm:
                            add_root_word(db, rid, lang=lk, lemma=lm, key=word_key(lm, lang),
                                          meaning=meaning_of.get(lm, ""), surfaces=surfs, title=title)

                # 文法の用例
                for g in result.grammar_points:
                    if add_grammar_example(db, lang=lk, item=g.item, topic=g.topic, explanation=g.explanation,
                                           example=g.example, title=title, text_id=text_id, added=today):
                        rep.grammar += 1
                        rep.unsorted += 0 if g.item else 1
                return rep
        except sqlite3.Error as e:
            raise StoreError(_t("err.save_failed", msg=str(e))) from e

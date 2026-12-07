"""学ぶ言語の解析設定。

configs/languages/{言語}.yaml があればそれを使い、なければ登録簿の情報から汎用の設定を組み立てる。
汎用の設定でも、翻訳・品詞分解・語根・構文の解析と単語帳・確認テストは使える。
文法の目次（data/grammar/）とコア語彙（data/core_vocab/）は、ある言語だけで使える。

設定の文章の「{native}」は、解析のときに学習者の母語の名前に置き換わる。
"""

from __future__ import annotations

from core.config_loader import PROJECT_ROOT, ColumnDef, CognateDef, LanguageConfig, list_languages
from core.grammar_book import load_catalog
from core.learner import LangInfo, Profile, Registry

# ラテン文字以外で書く言語（読みの列を足す）
NON_LATIN = {"ru", "uk", "el", "grc", "ar", "he", "fa", "hi", "sa", "zh", "ko", "ja"}


def generic_language(info: LangInfo) -> LanguageConfig:
    """YAML のない言語の、汎用の解析設定。"""
    t = info.ja
    cols = [ColumnDef(key="surface", label="語形 (Text)", format="bold",
                      description="本文に現れたとおりの語形（大文字・小文字も原文のまま）。")]
    if info.code in NON_LATIN:
        cols.append(ColumnDef(key="reading", label="読み", format="plain",
                              description="その語形の読み（ラテン文字の標準的な転写。中国語はピンイン、日本語はローマ字）。"))
    cols += [
        ColumnDef(key="lemma", label="辞書形 (Lemma)", format="italic",
                  description=f"{t}の辞書の見出し形。"),
        ColumnDef(key="grammar", label="品詞・文法役割",
                  description="品詞と文法情報を「・」区切りの{native}で（性・数・格・人称・時制・法・態など、その言語にある範疇）。"),
        ColumnDef(key="meaning", label="意味・語根リンク", root_links=True,
                  description="文脈に即した簡潔な{native}の意味。"),
    ]
    if info.code != "en":
        cols.append(ColumnDef(
            key="english", label="英語の関連語",
            description="この語と語源的につながっていて意味の手がかりになる英単語を 0〜3 個、「英単語（{native}での意味）」の形式で"
                        "「, 」区切り。偶然似ているだけの語は入れない。適切な語がなければ空文字。"))
    return LanguageConfig(
        language_name=info.key,
        display_name=f"{info.native} — {info.ja}",
        tags=[info.key, "decoding"],
        section_label="Section",
        table_columns=cols,
        root_cognates=CognateDef(
            label="関連語",
            description="この語根に由来する、学習者の理解に役立つ他言語（英語など）の語を 2〜5 個、「語（{native}での意味）」の形式で。"),
        system_prompt=(
            f"あなたは{t}の言語学・語源学に精通したチューターであり、{{native}}を母語とする学習者に向けて原文を精密に読み解きます。\n\n"
            "## タスク\n"
            "1. 自然で読みやすい{native}訳（直訳調になりすぎない。ただし原文の情報は落とさない）。\n"
            "2. 原文に現れるすべての語（句読点を除く）を出現順に 1 語ずつ分解する。同じ語形が複数回出ても、出現ごとに 1 行ずつ出す。"
            "分かち書きしない言語は、辞書の見出しになる単位で区切る。\n"
            "3. 理解の助けになる語根・語源を抽出する。\n"
            "4. 特筆すべき構文・文法事項を抽出し、学習者向けに簡潔に解説する。\n\n"
            "## 表記ルール\n"
            "- 文法用語は{native}で一般的な用語を用いる。\n"
            f"- 出力はすべて{{native}}（{t}の語形・語根を除く）。"
        ),
        root_extraction_rules=(
            "- 語根は「語幹＋ハイフン」などその言語で一般的な形で記す。\n"
            "- 同じ語根をもつ語の理解や、他の言語の語との結びつきに役立つ語根を優先する。\n"
            "- ごく基本的な機能語は原則として抽出しない。"
        ),
        grammar_extraction_rules=(
            "- 学習者が文法書の用例として蓄積する価値のある構文・語形変化・語順を抽出する。\n"
            "- topic はその事項の汎用的で短い名前にする（本文固有の語を含めない）。\n"
            "- 何も特筆すべき構文がなければ空リストでよい。"
        ),
        dictionary_entry="その言語の辞書の見出し語の慣習に従う。",
    )


def learning_languages(profile: Profile, registry: Registry,
                       default: str = "") -> tuple[dict[str, LanguageConfig], list[str]]:
    """プロフィールの学ぶ言語の解析設定（先頭が既定）と、設定ファイルの読み込みエラー。"""
    defined, errors = list_languages()
    keys = [k for k in profile.learning if k != profile.primary]
    if not keys:  # 学ぶ言語が未設定（以前の版のプロフィール）: 設定ファイルのある言語すべて（default が先頭）
        keys = sorted((k for k in defined if k != profile.primary), key=lambda k: k != default)
    out = {k: defined.get(k) or generic_language(registry.info(k)) for k in keys}
    return out, errors


def support(key: str) -> dict[str, bool]:
    """その言語で使える追加の機能（文法の目次・コア語彙・専用の解析設定）。"""
    defined, _ = list_languages()
    lang = defined.get(key)
    core = bool(lang and lang.core_vocab and (PROJECT_ROOT / lang.core_vocab).is_file())
    return {"config": lang is not None, "grammar": load_catalog(key, localized=False) is not None, "core": core}

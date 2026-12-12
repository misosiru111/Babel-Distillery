"""読む: 原文を解析し、確かめて、単語帳と文法書に保存する。"""

from __future__ import annotations

import os
import uuid

import pandas as pd
import streamlit as st

from core import i18n
from core import speech as ai_speech
from core.grammar_book import load_catalog
from core.i18n import t
from core.interlinear import DEFAULT_LAYERS, LAYERS, layer_label, sentence_texts
from core.interlinear import render as render_interlinear
from core.learner import default_subs, rank_known
from core.llm_analyzer import AnalysisResult, LLMError, analyze, normalize
from core.quiz import create_due_quizzes, tested_keys
from core.store import StoreError, db_file
from core.vocab import collect_entries, initial_flags, next_no, untested
from ui import context
from ui import speech as voice

ctx = context.get()
ss = st.session_state
lang, lk = ctx.lang, ctx.lang_key
registry, profile, settings, store = ctx.registry, ctx.profile, ctx.settings, ctx.store
ss.setdefault("source_text", "")
ss.setdefault("analysis", None)  # dict: id, result, lang, source, title, mode, subs, new0, level
ss.setdefault("save_results", None)


# ---------------------------------------------------------------------------
# 入力
# ---------------------------------------------------------------------------
def _paste_clipboard() -> None:
    try:
        import pyperclip

        text = pyperclip.paste()
    except Exception:  # noqa: BLE001 — クリップボードが使えない環境（サーバー上など）
        context.flash("warning", t("read.paste_failed"))
        return
    if text and text.strip():
        ss.source_text = text
    else:
        context.flash("info", t("read.paste_empty"))


def _clear() -> None:
    ss.source_text = ""


def _sample() -> None:
    ss.source_text = lang.sample
    if lang.sample_title:
        ss[f"title_{lk}"] = lang.sample_title


def _open_saved(text_id: int) -> None:
    """保存した文章の解析結果を、確認・微調整の画面に開き直す。"""
    tx = store.get_text(text_id)
    if not tx or tx["result"] is None:
        context.flash("warning", t("read.no_result"))
        return
    ss.source_text = tx["source"]
    ss[f"title_{tx['lang']}"] = tx["title"]
    ss.analysis = {"id": uuid.uuid4().hex[:8], "result": tx["result"], "lang": tx["lang"], "source": tx["source"],
                   "title": tx["title"], "mode": "saved", "subs": [], "new0": [False] * len(tx["result"].tokens),
                   "level": profile.level_of(tx["lang"])}
    ss.save_results = None


st.text_area(t("read.source"), key="source_text", height=170, label_visibility="collapsed",
             placeholder=lang.sample[:60] + " …" if lang.sample else t("read.placeholder"))

titles = store.titles(lk)
saved_texts = [x for x in store.texts(lk) if x["analyzed"]]
ranked = {k.language: (score, src) for k, score, src in rank_known(profile, registry, lk)}
sub_options = list(ranked) + sorted(
    (k for k in registry.languages if k not in ranked and k not in (lk, profile.primary)),
    key=lambda k: -registry.similarity(lk, k)[0],
)
n_chars = len(ss.source_text)
with st.container(horizontal=True, vertical_alignment="center", key="read_bar"):
    title = st.selectbox(
        t("read.title"), titles, index=None, key=f"title_{lk}", accept_new_options=True,
        placeholder=t("read.title_ph"), label_visibility="collapsed", icon=":material/bookmark:", width=340,
        help=t("read.title_help"),
    ) or ""
    with st.popover("", icon=":material/tune:", help=t("read.options")):
        sub_keys = st.multiselect(
            t("read.subs"), sub_options, default=default_subs(profile, registry, lk), key=f"subs_{lk}",
            format_func=lambda k: f"{registry.info(k).name} · {(ranked.get(k) or registry.similarity(lk, k))[0]:.2f}",
            placeholder=t("read.subs_none"), help=t("read.subs_help"),
        )
        allow_dup = st.checkbox(t("read.allow_dup"), key="allow_dup", help=t("read.allow_dup_help"))
    if saved_texts:
        with st.popover("", icon=":material/history:", help=t("read.saved_texts", n=len(saved_texts))):
            by_id = {x["id"]: x for x in saved_texts}
            pick = st.selectbox(
                t("read.saved_texts", n=len(saved_texts)), list(by_id), label_visibility="collapsed",
                format_func=lambda i: f"{by_id[i]['title']} · {by_id[i]['created'][:10]} · "
                                      f"{' '.join(by_id[i]['source'].split())[:40]}",
            )
            st.button(t("read.open"), on_click=_open_saved, args=(pick,), icon=":material/open_in_new:",
                      width="stretch")
    st.button("", icon=":material/content_paste:", help=t("read.paste"), on_click=_paste_clipboard)
    st.button("", icon=":material/ink_eraser:", help=t("read.clear"), on_click=_clear,
              disabled=not ss.source_text)
    if lang.sample and not ss.source_text:
        st.button(t("read.sample"), icon=":material/lightbulb:", type="tertiary", on_click=_sample)
    st.space("stretch")
    st.html(f'<div class="meta">{n_chars:,} / {settings.max_input_chars:,}</div>', width="content")
    run = st.button(t("read.run"), type="primary", icon=":material/play_arrow:", disabled=not ss.source_text.strip(),
                    key="run")

if run:
    src = ss.source_text.strip()
    llm = ctx.llm()
    if len(src) > settings.max_input_chars:
        st.error(t("read.too_long", n=f"{len(src):,}", max=f"{settings.max_input_chars:,}"))
    elif not llm.api_key and ctx.provider.kind != "anthropic":
        st.warning(t("read.no_key"), icon=":material/key:")
        st.page_link("app_pages/settings.py", label=t("nav.settings"), icon=":material/settings:")
    else:
        try:
            with st.spinner(t("read.running", model=llm.model)):
                subs = [registry.sublang(k, profile.level_of(k)) for k in sub_keys]
                level = profile.level_of(lk)
                result, mode = analyze(src, lang, llm, title=title.strip(), subs=subs, learner_level=level,
                                       native=ctx.native)
            index, _ = ctx.vocab(lk)
            new0 = initial_flags(result, lang, index, level)  # 解析した時点の単語の一覧で固定する
            ss.analysis = {"id": uuid.uuid4().hex[:8], "result": result, "lang": lk, "source": src,
                           "title": title.strip(), "mode": mode, "subs": list(sub_keys), "new0": new0, "level": level}
            ss.save_results = None
            st.rerun()
        except LLMError as e:
            st.error(str(e))

analysis = ss.analysis
if not analysis:
    st.stop()

# ---------------------------------------------------------------------------
# 確認・微調整
# ---------------------------------------------------------------------------
saved = ss.save_results is not None and ss.save_results.get("id") == analysis["id"]
aid = analysis["id"]
res: AnalysisResult = analysis["result"]
a_lk = analysis["lang"] if analysis["lang"] in ctx.languages else lk
a_lang = ctx.languages[a_lk]
if a_lk != lk:
    st.caption(t("read.other_language", name=ctx.name(a_lk)))

with st.container(horizontal=True, vertical_alignment="center"):
    layers = st.pills(t("read.layers"), list(LAYERS), selection_mode="multi", default=DEFAULT_LAYERS,
                      format_func=layer_label, key=f"layers_{aid}", label_visibility="collapsed")
    st.space("stretch")
    speech_bar = st.container(horizontal=True, vertical_alignment="center", width="content", gap="small")
interlinear_slot = st.container()

# --- 読み上げ（ブラウザの声は無料ですぐ鳴る。AI の声は作った文だけ、その音声で鳴らす）
sp = profile.speech
s_info = registry.info(a_lk)
s_texts = sentence_texts(res, a_lang, analysis["source"])
s_audio: dict[int, bytes] = {}
s_gem = settings.providers.get("gemini")
s_key = (os.getenv(s_gem.api_key_env, "") if s_gem else "").strip()
s_ai = sp.engine == "ai" and bool(s_key) and bool(s_texts)
if s_ai:
    s_dir = db_file(settings).parent / "speech"
    s_kw = dict(model=ai_speech.pick_model(context.tts_models(s_key, s_gem.base_url), sp.model),
                voice=sp.voice or ai_speech.DEFAULT_VOICE, language=s_info.en, style=a_lang.speech_style)
    s_audio = {i: w for i, x in enumerate(s_texts) if (w := ai_speech.cached(s_dir, x, **s_kw))}
with speech_bar:
    if s_texts:
        st.html(voice.button("all", t("speech.play_all"), t("speech.all")), width="content")
    s_missing = [i for i in range(len(s_texts)) if i not in s_audio]
    if s_ai and s_missing and st.button(t("speech.make", n=len(s_missing)), icon=":material/graphic_eq:",
                                        help=t("speech.make_help"), key=f"tts_make_{aid}"):
        try:
            with st.spinner(t("speech.making", n=len(s_missing))):
                for i in s_missing:
                    ai_speech.make(s_dir, s_texts[i], api_key=s_key, **s_kw)
        except LLMError as e:
            context.flash("error", str(e))
        st.rerun()
a_subs: list[str] = analysis.get("subs") or [x.language for x in res.sub_translations]
sub_labels = {k: registry.info(k).label for k in a_subs}

col_keys = [c.key for c in a_lang.table_columns]
new0: list[bool] = list(analysis.get("new0") or [])
new0 += [False] * (len(res.tokens) - len(new0))
a_catalog = load_catalog(a_lk)

tab_w, tab_r, tab_g, tab_t = st.tabs([
    f":material/table_view: {t('read.tab_words')}", f":material/park: {t('read.tab_roots')}",
    f":material/account_tree: {t('read.tab_grammar')}", f":material/translate: {t('read.tab_translation')}",
])
with tab_w:
    tok_df = pd.DataFrame(
        [{"new": bool(new0[i]), **{k: x.cells.get(k, "") for k in col_keys}, "roots": ", ".join(x.roots)}
         for i, x in enumerate(res.tokens)],
        columns=["new"] + col_keys + ["roots"],
    )
    tok_cfg = {c.key: st.column_config.TextColumn(i18n.label("col", c.key, c.label)) for c in a_lang.table_columns}
    tok_cfg["new"] = st.column_config.CheckboxColumn(t("read.col_new"), width="small", default=False,
                                                     help=t("read.col_new_help"))
    tok_cfg["roots"] = st.column_config.TextColumn(t("read.col_roots"), help=t("read.col_roots_help"))
    tok_edit = st.data_editor(tok_df, column_config=tok_cfg, num_rows="dynamic", width="stretch", hide_index=True,
                              key=f"tok_{aid}", alt=t("read.alt_words", n=len(res.tokens)))
with tab_r:
    root_df = pd.DataFrame(
        [{"root": r.root, "meaning": r.meaning, "cognates": " / ".join(r.cognates), "origin": r.origin,
          "derived_words": ", ".join(r.derived_words)} for r in res.roots],
        columns=["root", "meaning", "cognates", "origin", "derived_words"],
    )
    root_edit = st.data_editor(
        root_df, num_rows="dynamic", width="stretch", hide_index=True, key=f"root_{aid}",
        alt=t("read.alt_roots", n=len(res.roots)),
        column_config={
            "root": st.column_config.TextColumn(t("read.root"), required=True),
            "meaning": st.column_config.TextColumn(t("read.root_meaning")),
            "cognates": st.column_config.TextColumn(
                a_lang.root_cognates.label if i18n.language() == "ja" else t("read.cognates"), width="large",
                                                    help=t("read.cognates_help")),
            "origin": st.column_config.TextColumn(t("read.origin")),
            "derived_words": st.column_config.TextColumn(t("read.derived")),
        },
    )
with tab_g:
    gr_df = pd.DataFrame(
        [{"topic": g.topic, "item": g.item or "_", "explanation": g.explanation, "example": g.example}
         for g in res.grammar_points],
        columns=["topic", "item", "explanation", "example"],
    )
    gr_cfg = {
        "topic": st.column_config.TextColumn(t("read.topic"), required=True),
        "explanation": st.column_config.TextColumn(t("read.explanation")),
        "example": st.column_config.TextColumn(t("read.example")),
    }
    if a_catalog:
        _items = a_catalog.items
        gr_cfg["item"] = st.column_config.SelectboxColumn(
            t("read.item"), options=["_"] + list(_items), help=t("read.item_help"),
            format_func=lambda k: f"{_items[k].chapter} › {_items[k].title}" if k in _items else t("grammar.unsorted"),
        )
    gr_edit = st.data_editor(
        gr_df, num_rows="dynamic", width="stretch", hide_index=True, key=f"gr_{aid}", column_config=gr_cfg,
        alt=t("read.alt_grammar", n=len(res.grammar_points)),
        column_order=["topic", "item", "explanation", "example"] if a_catalog else ["topic", "explanation", "example"],
    )
with tab_t:
    translation = st.text_area(ctx.name(profile.primary), value=res.translation, key=f"tr_{aid}", height=110)
    sub_texts = {k: st.text_area(registry.info(k).name, value=res.sub_text(k), key=f"tr_{aid}_{k}", height=90)
                 for k in a_subs}


def _split_csv(v) -> list[str]:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return []
    return [x.strip() for x in str(v).replace("、", ",").split(",") if x.strip()]


def _s(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def _truthy(v) -> bool:
    try:
        return bool(v) and not pd.isna(v)
    except (TypeError, ValueError):
        return False


edited = normalize(
    {
        "translation": translation,
        "sub_translations": [{"language": k, "text": v} for k, v in sub_texts.items()],
        "tokens": [
            {**{k: _s(row.get(k)) for k in col_keys}, "roots": _split_csv(row.get("roots")),
             "new": _truthy(row.get("new"))}
            for row in tok_edit.to_dict("records") if any(_s(row.get(k)).strip() for k in col_keys)
        ],
        "roots": [
            {"root": _s(r.get("root")), "meaning": _s(r.get("meaning")), "origin": _s(r.get("origin")),
             "derived_words": _split_csv(r.get("derived_words")),
             "cognates": [x.strip() for x in _s(r.get("cognates")).replace("\n", "/").split("/") if x.strip()]}
            for r in root_edit.to_dict("records")
        ],
        "grammar_points": [
            {"topic": _s(g.get("topic")), "item": _s(g.get("item")).strip("_"), "explanation": _s(g.get("explanation")),
             "example": _s(g.get("example"))}
            for g in gr_edit.to_dict("records")
        ],
    },
    a_lang,
)
# 表に出していない列（語形変化の型・文法特徴）は解析結果から引き継ぐ
_sc, _lc = a_lang.surface_column, a_lang.lemma_column
if len(edited.tokens) == len(res.tokens):
    for _t, _o in zip(edited.tokens, res.tokens):
        _t.paradigm, _t.features = _o.paradigm, list(_o.features)
else:
    _orig = {(_o.cells.get(_sc, ""), _o.cells.get(_lc, "")): _o for _o in res.tokens}
    for _t in edited.tokens:
        _o = _orig.get((_t.cells.get(_sc, ""), _t.cells.get(_lc, "")))
        if _o:
            _t.paradigm, _t.features = _o.paradigm, list(_o.features)

# --- 新出単語: 単語の一覧に反映する語
a_index, a_quizzes = ctx.vocab(a_lk)
new_flags = [x.new for x in edited.tokens]
entries = collect_entries(edited, a_lang, new_flags, new0, a_index, original=res,
                          source_text=analysis["source"], start_no=next_no(a_index))
n_new = sum(1 for e in entries if e.action == "new")
n_known = sum(1 for e in entries if e.action == "known")
size = settings.quiz_batch_size

with interlinear_slot:
    st.html(render_interlinear(
        res, a_lang, analysis["source"], layers=layers, uid=aid,
        cells_override=[x.cells for x in edited.tokens],
        primary_code=registry.info(profile.primary).code,
        sub_codes={k: registry.info(k).code for k in a_subs},
        new_flags=new_flags,
        speak_button=(lambda i: voice.button(str(i), t("speech.play_sentence"))) if s_texts else None,
    ))
    if s_texts:
        voice.install(s_texts, langs=list(dict.fromkeys(x for x in (s_info.code, a_lang.speech_lang) if x)),
                      rate=sp.rate, mode="ai" if s_ai else "browser",
                      msg_no_voice=t("speech.no_voice", lang=s_info.name), msg_no_speech=t("speech.no_speech"))
        voice.audio_slots(s_audio)

# ---------------------------------------------------------------------------
# 保存
# ---------------------------------------------------------------------------
save_title = title.strip() or analysis["title"]
n_unsorted = sum(1 for g in edited.grammar_points if not g.item) if a_catalog else 0
with st.container(horizontal=True, vertical_alignment="center", key="save_bar"):
    if saved:
        r = ss.save_results["report"]
        st.badge(t("read.saved_badge"), icon=":material/check:", color="gray")
        st.badge(t("read.b_new", n=len(r.new_words)), color="gray")
        st.badge(t("read.b_untested", n=len(untested(a_index, tested_keys(a_quizzes)))), color="gray")
    else:
        after = len(untested(a_index, tested_keys(a_quizzes))) + n_new
        st.badge(t("read.b_new", n=n_new), icon=":material/fiber_new:", color="primary" if n_new else "gray",
                 help=t("read.b_new_help"))
        if n_known:
            st.badge(t("read.b_known", n=n_known), color="gray")
        st.badge(t("read.b_grammar", n=len(edited.grammar_points)) + (f" · {t('grammar.unsorted')} {n_unsorted}"
                 if n_unsorted else ""), color="gray")
        st.badge(t("read.b_roots", n=len(edited.roots)), color="gray")
        st.badge(t("read.b_quiz", n=after // size) if after >= size else t("read.b_to_quiz", n=size - after),
                 icon=":material/task_alt:", color="gray")
    st.space("stretch")
    do_save = st.button(t("read.save"), type="primary", icon=":material/save:", disabled=not save_title or saved,
                        help=None if save_title else t("read.need_title"), key="save")

if do_save:
    try:
        rep = store.save_analysis(lang=a_lang, title=save_title, source=analysis["source"], result=edited,
                                  entries=entries, sub_labels=sub_labels, allow_duplicate=allow_dup)
        ss.save_results = {"id": aid, "report": rep}
        ctx.refresh()
        context.flash("success", t("read.saved_toast", title=save_title))
        if rep.new_words:  # 新出単語がたまっていれば確認テストを作る
            try:
                with st.spinner(t("read.making_quiz")):
                    made = create_due_quizzes(store, settings, a_lang, primary=ctx.native.ja,
                                              labels=ctx.dir_labels(a_lk), s=ctx.llm(), native_en=ctx.native.en)
                if made:
                    context.flash("success", t("quiz.made", n=len(made)))
            except (LLMError, StoreError) as e:
                context.flash("warning", t("read.quiz_failed", msg=str(e)))
            ctx.refresh()
        st.rerun()
    except StoreError as e:
        st.error(str(e))

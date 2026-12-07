"""ホーム: やり込み度の世界地図と、言語ごとの到達度。"""

from __future__ import annotations

import html
from pathlib import Path

import streamlit as st

from core.i18n import t
from core.mastery import STAGES, LangMastery, all_mastery
from core.world import map_payload
from ui import context

ASSETS = Path(__file__).resolve().parent.parent / "assets"
MAP_TEXT = ("zoom_in", "zoom_out", "fit", "fit_title", "hint", "none", "full", "more", "foot", "hud",
            "fs", "fs_exit", "fs_title", "fs_exit_title")


@st.cache_resource(show_spinner=False)
def _world_map():
    return st.components.v2.component(
        "world_map",
        css=(ASSETS / "world_map.css").read_text(encoding="utf-8"),
        js=(ASSETS / "world_map.js").read_text(encoding="utf-8"),
    )


def _gauge(level: float) -> str:
    """5 段の目盛り（段階の途中は按分して塗る）。"""
    segs = "".join(
        f'<s><i style="width:{max(0.0, min(1.0, level * STAGES - i)) * 100:.0f}%"></i></s>' for i in range(STAGES)
    )
    return f'<span class="gauge">{segs}</span>'


def _row(m: LangMastery) -> str:
    e = html.escape
    if m.primary:
        stage, detail = t("stage.native"), ""
    else:
        stage = t("stage.n", n=m.stage) + (t("stage.declared") if m.by_declared else "")
        bits = []
        if m.core_size:
            bits.append(f"{m.confirmed} / {m.core_size}")
            if m.next_goal:
                bits.append(t("home.next", n=m.next_goal - m.confirmed))
        if m.bridge > 0:
            bits.append(t("stage.bridge", src=m.bridge_from, n=f"{m.bridge * STAGES:.1f}"))
        detail = " · ".join(bits)
    return (f'<div class="lg"><div class="nm">{e(m.name)}</div>{_gauge(m.own)}'
            f'<div class="stg">{e(stage)}</div><div class="dt">{e(detail)}</div></div>')


ctx = context.get()
profile = ctx.profile
states = {k: ctx.vocab(k) for k in ctx.languages}
ms = all_mastery(registry=ctx.registry, profile=profile, languages=ctx.languages, states=states)
shown = [m for m in ms.values() if m.primary or m.configured or m.declared is not None]
shown.sort(key=lambda m: (not m.primary, -m.own, m.name))

payload = map_payload(ms, ctx.registry.info(profile.primary).code)
payload["fill"] = True  # 画面の下端まで広げる
payload["langs"] = [[m.name, round(m.own * STAGES, 3), t("stage.native") if m.primary else t("stage.n", n=m.stage)]
                    for m in shown]
payload["t"] = {k: t(f"map.{k}") for k in MAP_TEXT}
_world_map()(data=payload, key="home_world_map", height="content")

with st.container(horizontal=True, vertical_alignment="center"):
    st.html(f'<div class="label" style="margin:0">{html.escape(t("home.languages"))}</div>')
    with st.popover("", icon=":material/help:", help=t("home.howto_title")):
        st.markdown(t("home.howto"))
st.html(f'<div class="lgs">{"".join(_row(m) for m in shown)}</div>')

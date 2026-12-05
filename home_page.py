"""ホーム画面: やり込み度の世界地図と、言語ごとの到達度。"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Callable

import streamlit as st

from core.config_loader import LanguageConfig, Settings
from core.learner import Profile, Registry
from core.mastery import STAGES, LangMastery, all_mastery
from core.world import map_payload

ASSETS = Path(__file__).resolve().parent / "assets"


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
        stage, detail, sub = "母語", "主訳の言語", []
    else:
        stage = f"段階 {m.stage}" + ("（自己申告）" if m.by_declared else "")
        sub = []
        if m.core_size:
            detail = f"確認済み {m.confirmed} / {m.core_size}語"
            if m.next_goal:
                detail += f" · 次の段階まで あと{m.next_goal - m.confirmed}語"
            else:
                detail += " · 踏破"
            if m.one_way:
                sub.append(f"片方向のみ正解 {m.one_way}")
            if m.learning:
                sub.append(f"確認待ち {m.learning}")
            if m.confirmed_other:
                sub.append(f"コア語彙以外 {m.confirmed_other}")
        elif m.configured:
            detail = "コア語彙リストが未設定（言語のYAMLの core_vocab）"
        else:
            detail = "自己申告の段階のみ（言語の設定を追加するとテストで伸ばせます）"
        if m.declared is not None and not m.by_declared:
            sub.append(f"自己申告 段階{m.declared}")
        if m.bridge > 0:
            sub.append(f"{m.bridge_from}から橋渡し +{m.bridge * STAGES:.1f}段階")
    return (
        f'<div class="lg"><div class="nm">{e(m.name)}</div>{_gauge(m.own)}'
        f'<div class="stg">{e(stage)}</div>'
        f'<div class="dt">{e(detail)}' + (f'<span>{e(" · ".join(sub))}</span>' if sub else "") + "</div></div>"
    )


def render(
    *, settings: Settings, registry: Registry, profile: Profile, languages: dict[str, LanguageConfig],
    vault_root: str, vault_ok: bool, vocab_state: Callable[[str, str], tuple],
) -> None:
    states = {k: vocab_state(vault_root, k) for k in languages} if vault_ok else {}
    ms = all_mastery(registry=registry, profile=profile, languages=languages, states=states)
    shown = [m for m in ms.values() if m.primary or m.configured or m.declared is not None]
    shown.sort(key=lambda m: (not m.primary, -m.own, m.name))

    payload = map_payload(ms, registry.info(profile.primary).code)
    payload["fill"] = True  # 画面の下端まで広げる
    payload["langs"] = [  # 地図の左上に出す、言語ごとの到達度
        [m.name, round(m.own * STAGES, 3), "母語" if m.primary else f"段階{m.stage}"] for m in shown
    ]
    _world_map()(data=payload, key="home_world_map", height="content")

    # --- 言語ごとの到達度（詳細）
    st.markdown('<div class="label">Languages — 到達度</div>'
                f'<div class="lgs">{"".join(_row(m) for m in shown)}</div>', unsafe_allow_html=True)

    unset = [ms[k.language].name for k in profile.known if k.stage is None and k.language in ms]
    if unset:
        st.caption(f"{'・'.join(unset)}の段階が未設定です。サイドバーの「学習者プロフィール」で自己申告の段階（0〜5）を"
                   "設定すると、確認テストの結果がたまるまでの目安として地図に反映されます。")
    if not vault_ok:
        st.caption("Vault が未設定のため、確認テストの結果は地図に反映されていません。")

    with st.expander("地図の見方"):
        st.markdown(
            "- **国の白さ**：その国で話が通じる人の割合です。言語ごとの話者の割合とあなたの到達度から計算します"
            "（1 − Π（1 − 話者の割合 × 到達度））。ほぼ全員が話す言語を1つ踏破すると、その国は真っ白になります。"
            "多言語の国は、地図データにある言語をすべて踏破すると真っ白になります。\n"
            "- **到達度**：言語ごとのコア語彙（よく使われる順の基本語）のうち、確認テストで両方向とも正解した語と"
            "「既知」にした語を数えます。全体の1/16・1/8・1/4・1/2・全部で、段階1〜5になります。\n"
            "- **橋渡し**：近い言語（ラテン語とイタリア語など）の到達度が、まだ学んでいない言語に少しだけ上乗せされます"
            "（最大で1段階分）。\n"
            "- **自己申告の段階**：すでに読める言語は、プロフィールで申告した段階を下限にします。\n"
            "- **WORLD REACH**：世界の人口のうち、あなたと話が通じる人の割合です。\n\n"
            "データ：地図 Natural Earth（パブリックドメイン）、国ごとの言語の話者の割合 Unicode CLDR、"
            "コア語彙 DCC Latin Core Vocabulary（CC BY-SA）・New General Service List 1.2（CC BY-SA 4.0）。"
        )

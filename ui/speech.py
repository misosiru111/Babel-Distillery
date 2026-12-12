"""文章の読み上げの画面側: 読み上げボタンと、ボタンを押したときに鳴らす仕組み。

- ブラウザの声: Web Speech API（speechSynthesis）。無料ですぐ鳴る。声は OS とブラウザに入っているもの。
  その言語の声がなければ、言語の設定の speech_lang の声で読む（ラテン語 → イタリア語）。
- AI の声: core/speech.py で作った文ごとの音声（st.audio）を、見えない場所に置いておき、ボタンで鳴らす。
  まだ作っていない文があるときは、ブラウザの声で読む。

ボタンは HTML の <button class="say" data-say="0">（文の番号、全文は "all"）。
クリックはページ全体で 1 か所で受ける（再実行でボタンが作り直されても動く）。
もう一度押すと止まる。全文は文ごとに順に読み、いま読んでいる文のボタンに印を付ける。
"""

from __future__ import annotations

import html
import json

import streamlit as st

# st.html は SVG を取り除くので、画面のほかのアイコンと同じ Material Symbols の字形を使う（ui/style.py の .say i）
SPEAKER = '<i aria-hidden="true">volume_up</i>'


def button(key: str, title: str, label: str = "") -> str:
    """読み上げボタンの HTML。key は文の番号（0 から）か "all"。"""
    t = html.escape(title)
    text = f"<span>{html.escape(label)}</span>" if label else ""
    cls = "say say-all" if label else "say"
    return f'<button type="button" class="{cls}" data-say="{key}" title="{t}" aria-label="{t}">{SPEAKER}{text}</button>'


_SCRIPT = """<script>
(() => {
  window.__ttsCfg = __CFG__;
  if (window.__ttsInit) return;
  window.__ttsInit = true;
  const synth = window.speechSynthesis;
  let run = 0;  // 再生のたびに増やす。古い再生の続きはこれで止める
  const marks = () => document.querySelectorAll('.say.on, .say.cur');
  const stop = () => {
    run++;
    if (synth) synth.cancel();
    document.querySelectorAll('audio.tts-on').forEach(a => { a.classList.remove('tts-on'); a.pause(); });
    marks().forEach(b => b.classList.remove('on', 'cur'));
  };
  const voices = () => new Promise(res => {
    const v = synth.getVoices();
    if (v.length) return res(v);
    const timer = setTimeout(() => res(synth.getVoices()), 1000);
    synth.addEventListener('voiceschanged', () => { clearTimeout(timer); res(synth.getVoices()); }, { once: true });
  });
  const base = l => (l || '').toLowerCase().replace('_', '-').split('-')[0];
  const pick = (vs, langs) => {
    const score = v => (/natural|online|neural|google/i.test(v.name) ? 2 : 0) + (v.default ? 1 : 0);
    for (const lang of langs) {
      const m = vs.filter(v => base(v.lang) === lang).sort((a, b) => score(b) - score(a));
      if (m.length) return m[0];
    }
    return null;
  };
  const note = (btn, msg) => {
    const s = document.createElement('span');
    s.className = 'say-note';
    s.textContent = msg;
    btn.after(s);
    setTimeout(() => s.remove(), 5000);
  };
  const audioOf = i => document.querySelector('.st-key-ttsa_' + i + ' audio');
  const mark = (btn, i) => {
    document.querySelectorAll('.say.cur').forEach(b => b.classList.remove('cur'));
    const r = document.querySelector('.say[data-say="' + i + '"]');
    if (r && r !== btn) r.classList.add('cur');
  };
  document.addEventListener('click', async (e) => {
    const btn = e.target.closest && e.target.closest('.say[data-say]');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    const playing = btn.classList.contains('on');
    stop();
    if (playing) return;  // 鳴っているボタンをもう一度押したら止めるだけ
    const cfg = window.__ttsCfg || { texts: [] };
    const k = btn.dataset.say;
    const list = k === 'all' ? cfg.texts.map((_, i) => i) : [Number(k)];
    const me = run;
    const live = () => me === run;
    btn.classList.add('on');
    const done = () => { if (live()) marks().forEach(b => b.classList.remove('on', 'cur')); };
    if (cfg.mode === 'ai' && list.every(i => audioOf(i))) {
      for (const i of list) {
        if (!live()) return;
        mark(btn, i);
        const a = audioOf(i);
        a.currentTime = 0;
        a.playbackRate = cfg.rate || 1;
        a.classList.add('tts-on');
        await new Promise(res => { a.onended = res; a.onpause = res; a.play().catch(res); });
        a.classList.remove('tts-on');
      }
      return done();
    }
    if (!synth) { note(btn, cfg.msgNoSpeech); return done(); }
    const v = pick(await voices(), cfg.langs || []);
    if (!live()) return;
    if (!v) { note(btn, cfg.msgNoVoice); return done(); }
    for (const i of list) {
      if (!live()) return;
      mark(btn, i);
      await new Promise(res => {
        const u = new SpeechSynthesisUtterance(cfg.texts[i] || '');
        u.voice = v;
        u.lang = v.lang;
        u.rate = cfg.rate || 1;
        u.onend = res;
        u.onerror = res;
        synth.speak(u);
      });
    }
    done();
  }, true);
})();
</script>"""


def install(texts: list[str], *, langs: list[str], rate: float, mode: str, msg_no_voice: str,
            msg_no_speech: str) -> None:
    """読み上げの設定をページに渡す（クリックを受ける仕組みは最初の 1 回だけ入れる）。

    langs: ブラウザの声を探す言語コード（先頭から順に）。mode: browser / ai。
    """
    cfg = json.dumps({"texts": texts, "langs": langs, "rate": rate, "mode": mode,
                      "msgNoVoice": msg_no_voice, "msgNoSpeech": msg_no_speech}, ensure_ascii=False)
    st.html(_SCRIPT.replace("__CFG__", cfg.replace("</", "<\\/")), unsafe_allow_javascript=True)


def audio_slots(audio: dict[int, bytes]) -> None:
    """AI の声の音声を見えない場所に置く（ボタンで鳴らす）。"""
    if not audio:
        return
    with st.container(key="ttsbox"):
        for i, wav in sorted(audio.items()):
            with st.container(key=f"ttsa_{i}"):
                st.audio(wav, format="audio/wav")

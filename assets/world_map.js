// Babel-Distillery — ホーム画面の点描世界地図（Streamlit components v2）
//
// data = { dots: {cols, rows, codes, runs}, countries: {CC: {n, w, r, pop, reach, rows, more}},
//          reach, reached, total, origin }
//
// 演出
//   - 最初の表示: 主言語の国から波が広がって世界が現れる
//   - カーソル: レンズ（魚眼で拡大）と明かり（未踏の陸が浮かび上がる）、わずかな視差
//   - 国にカーソルを合わせると、その国の点が脈打ち、波紋が出て、詳細がカーソルを追いかける

const ROW = Math.sqrt(3) / 2;
const PAD = 0.025;          // 地図の周りの余白（幅に対する割合）
const LENS_R = 112;         // レンズの半径（CSS px）
const LENS_K = 1.55;        // レンズの倍率（中心で 1 + K 倍）
const PARALLAX = 7;         // 視差の最大量（CSS px）
const INTRO_MS = 2300;
const BG = "#0a0a0a";

const tone = (w) => 0.15 + 0.85 * Math.pow(Math.max(0, Math.min(1, w)), 0.85);
const gray = (v) => {
  const g = Math.round(Math.max(0, Math.min(1, v)) * 255);
  return `rgb(${g},${g},${g})`;
};
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const easeOut = (p) => 1 - Math.pow(1 - p, 3);
const easeInOut = (p) => 0.5 - Math.cos(Math.PI * p) / 2;

function skeleton(parent) {
  const root = document.createElement("div");
  root.className = "wm";
  root.innerHTML = `
    <canvas></canvas>
    <div class="hud"><div class="k">World reach</div><div class="v"></div><div class="s"></div></div>
    <div class="legend"><span>未踏</span>${"<i></i>".repeat(6)}<span>踏破</span></div>
    <div class="tip"></div>`;
  parent.appendChild(root);
  root.querySelectorAll(".legend i").forEach((el, i) => (el.style.background = gray(tone(i / 5))));
  return root;
}

function tipHTML(c) {
  const rows = c.rows
    .map(([name, pct, level, status]) => {
      const seg = [0, 1, 2, 3, 4]
        .map((i) => `<s><i style="width:${Math.max(0, Math.min(1, level - i)) * 100}%"></i></s>`)
        .join("");
      return `<div class="r"><div><div class="n">${esc(name)}</div><div class="st">${esc(status)}</div></div>
        <div class="p">${esc(pct)}</div><div class="g">${seg}</div></div>`;
    })
    .join("");
  const more = c.more > 0 ? `<div class="more">ほか ${c.more} 言語</div>` : "";
  return `<div class="h"><b>${esc(c.n)}</b><span>${esc(c.r)}</span></div>
    <div class="bar"><i style="width:${(c.w * 100).toFixed(1)}%"></i></div>
    ${rows}${more}
    <div class="f">人口 ${esc(c.pop)} · 通じる人 ${esc(c.reach)}</div>`;
}

export default function (component) {
  const { data, parentElement } = component;
  if (!data || !data.dots) return;

  let root = parentElement.querySelector(".wm");
  const fresh = !root;
  if (fresh) root = skeleton(parentElement);
  const S = root.__wm || (root.__wm = {});
  if (S.cleanup) S.cleanup();

  const canvas = root.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const tip = root.querySelector(".tip");
  const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---- 点の配置（六角格子のランレングスを展開）
  const D = data.dots;
  const C = data.countries || {};
  const codes = D.codes;
  const cols = D.cols;
  const rows = D.rows;
  const runs = D.runs;
  let n = 0;
  for (let i = 2; i < runs.length; i += 4) n += runs[i];
  const gx = new Float32Array(n);
  const gy = new Float32Array(n);
  const ci = new Uint16Array(n);
  const cell = new Int32Array(rows * cols).fill(-1);
  const members = codes.map(() => []);
  let k = 0;
  for (let i = 0; i < runs.length; i += 4) {
    const r = runs[i], c0 = runs[i + 1], len = runs[i + 2], idx = runs[i + 3];
    for (let c = c0; c < c0 + len; c++) {
      gx[k] = c + 0.5 + (r & 1) * 0.5;
      gy[k] = r * ROW + 0.5;
      ci[k] = idx;
      cell[r * cols + c] = k;
      members[idx].push(k);
      k++;
    }
  }
  const W = cols + 1;
  const H = (rows - 1) * ROW + 1;
  const wv = codes.map((cc) => (C[cc] ? C[cc].w : 0));
  const tiny = new Set(D.tiny || []);
  root.style.aspectRatio = `1 / ${((1 - 2 * PAD) * H) / W + 2 * PAD}`;

  // ---- 表示の状態
  const L = { w: 0, h: 0, unit: 1, x0: 0, y0: 0, dpr: 1 };
  const mouse = { x: 0, y: 0, in: false, seen: false };
  const lens = { x: 0, y: 0, s: 0 };
  const par = { x: 0, y: 0 };
  const tipPos = { x: 0, y: 0, w: 0, h: 0 };
  let hover = -1;
  let ripples = [];
  let raf = 0;
  let intro = null;
  const staticCanvas = document.createElement("canvas");
  const sctx = staticCanvas.getContext("2d");

  const X = (i) => L.x0 + gx[i] * L.unit;
  const Y = (i) => L.y0 + gy[i] * L.unit;
  const radius = (w) => L.unit * (0.32 + 0.12 * w);

  function layout() {
    const w = root.clientWidth;
    const h = root.clientHeight;
    if (!w || !h) return false;
    L.w = w;
    L.h = h;
    L.dpr = Math.min(2, window.devicePixelRatio || 1);
    L.unit = (w * (1 - 2 * PAD)) / W;
    L.x0 = w * PAD;
    L.y0 = (h - H * L.unit) / 2;
    for (const cv of [canvas, staticCanvas]) {
      cv.width = Math.round(w * L.dpr);
      cv.height = Math.round(h * L.dpr);
    }
    drawStatic();
    return true;
  }

  function drawStatic() {
    sctx.setTransform(L.dpr, 0, 0, L.dpr, 0, 0);
    sctx.fillStyle = BG;
    sctx.fillRect(0, 0, L.w, L.h);
    members.forEach((list, idx) => {
      const w = wv[idx];
      const r = radius(w);
      sctx.fillStyle = gray(tone(w));
      sctx.beginPath();
      for (const i of list) {
        const x = X(i), y = Y(i);
        sctx.moveTo(x + r, y);
        sctx.arc(x, y, r, 0, Math.PI * 2);
      }
      sctx.fill();
    });
  }

  // ---- レンズ（魚眼）: 点の位置・大きさ・明るさ
  function lensed(x, y) {
    const dx = x - lens.x, dy = y - lens.y;
    const d = Math.hypot(dx, dy);
    if (lens.s < 0.01 || d >= LENS_R) return [x, y, 1, 0];
    const t = d / LENS_R;
    const K = LENS_K * lens.s;
    const f = t > 1e-6 ? ((1 + K) * t) / (1 + K * t) / t : 1 + K;
    const near = (1 - t) * (1 - t);
    return [lens.x + dx * f, lens.y + dy * f, 1 + K * near * 0.75, near * lens.s];
  }

  function dot(x, y, r) {
    ctx.moveTo(x + r, y);
    ctx.arc(x, y, r, 0, Math.PI * 2);
  }

  function drawLens() {
    // 静止画のレンズの範囲を消して、ずらした点を描き直す
    ctx.fillStyle = BG;
    ctx.beginPath();
    ctx.arc(lens.x, lens.y, LENS_R + 1, 0, Math.PI * 2);
    ctx.fill();
    const reach = LENS_R + 3;
    const gxl = (lens.x - par.x - L.x0) / L.unit;
    const gyl = (lens.y - par.y - L.y0) / L.unit;
    const rg = reach / L.unit;
    const r0 = Math.max(0, Math.floor((gyl - rg - 0.5) / ROW));
    const r1 = Math.min(rows - 1, Math.ceil((gyl + rg - 0.5) / ROW));
    const c0 = Math.max(0, Math.floor(gxl - rg - 1));
    const c1 = Math.min(cols - 1, Math.ceil(gxl + rg));
    for (let r = r0; r <= r1; r++) {
      for (let c = c0; c <= c1; c++) {
        const i = cell[r * cols + c];
        if (i < 0 || ci[i] === hover) continue;
        const x = X(i) + par.x, y = Y(i) + par.y;
        if (Math.hypot(x - lens.x, y - lens.y) >= reach) continue;
        const [nx, ny, sz, light] = lensed(x, y);
        const w = wv[ci[i]];
        const b = tone(w);
        ctx.fillStyle = gray(b + (1 - b) * light * 0.34);
        ctx.beginPath();
        dot(nx, ny, radius(w) * sz);
        ctx.fill();
      }
    }
    ctx.strokeStyle = `rgba(255,255,255,${0.07 * lens.s})`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(lens.x, lens.y, LENS_R * 0.995, 0, Math.PI * 2);
    ctx.stroke();
  }

  function drawHover(t) {
    if (hover < 0) return;
    // 明るさは「踏破」と紛れない程度に上げ、大きさの脈動で目立たせる
    const w = wv[hover];
    const b = tone(w);
    const pulse = 1.22 + 0.14 * Math.sin(t / 210);
    ctx.fillStyle = gray(b + (1 - b) * 0.42);
    ctx.beginPath();
    for (const i of members[hover]) {
      const [nx, ny, sz] = lensed(X(i) + par.x, Y(i) + par.y);
      dot(nx, ny, radius(Math.max(w, 0.4)) * sz * pulse);
    }
    ctx.fill();
  }

  function drawRipples(t) {
    ripples = ripples.filter((rp) => t - rp.t0 < 760);
    for (const rp of ripples) {
      const p = (t - rp.t0) / 760;
      ctx.strokeStyle = `rgba(255,255,255,${0.42 * (1 - p)})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(rp.x, rp.y, 5 + 64 * easeOut(p), 0, Math.PI * 2);
      ctx.stroke();
    }
  }

  function drawCursor() {
    ctx.strokeStyle = "rgba(255,255,255,.85)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(mouse.x, mouse.y, 5.5, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = "#fff";
    ctx.beginPath();
    ctx.arc(mouse.x, mouse.y, 1.2, 0, Math.PI * 2);
    ctx.fill();
  }

  function originPoint() {
    const idx = codes.indexOf(data.origin);
    const list = idx >= 0 ? members[idx] : [];
    if (!list.length) return [L.w / 2, L.h / 2];
    let sx = 0, sy = 0;
    for (const i of list) {
      sx += X(i);
      sy += Y(i);
    }
    return [sx / list.length, sy / list.length];
  }

  // ---- 1 フレーム
  function frame(t) {
    raf = 0;
    if (!L.w && !layout()) return;
    lens.x += (mouse.x - lens.x) * 0.24;
    lens.y += (mouse.y - lens.y) * 0.24;
    lens.s += ((mouse.in && !reduce ? 1 : 0) - lens.s) * 0.13;
    const tx = mouse.in && !reduce ? ((mouse.x - L.w / 2) / L.w) * -2 * PARALLAX : 0;
    const ty = mouse.in && !reduce ? ((mouse.y - L.h / 2) / L.h) * -2 * PARALLAX : 0;
    par.x += (tx - par.x) * 0.07;
    par.y += (ty - par.y) * 0.07;

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = BG;
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    let more = mouse.in || lens.s > 0.01 || ripples.length > 0 || Math.abs(par.x) + Math.abs(par.y) > 0.05;
    if (intro) {
      const p = Math.min(1, (t - intro.t0) / INTRO_MS);
      const rad = easeInOut(p) * intro.max;
      ctx.save();
      ctx.beginPath();
      ctx.arc(intro.x * L.dpr, intro.y * L.dpr, Math.max(0.1, rad * L.dpr), 0, Math.PI * 2);
      ctx.clip();
      ctx.drawImage(staticCanvas, 0, 0);
      ctx.restore();
      ctx.setTransform(L.dpr, 0, 0, L.dpr, 0, 0);
      for (const [dr, a] of [[0, 0.55], [-14, 0.18]]) {
        ctx.strokeStyle = `rgba(255,255,255,${a * (1 - p)})`;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.arc(intro.x, intro.y, Math.max(0.1, rad + dr), 0, Math.PI * 2);
        ctx.stroke();
      }
      countUp(p);
      if (p >= 1) intro = null;
      more = true;
    } else {
      ctx.drawImage(staticCanvas, Math.round(par.x * L.dpr), Math.round(par.y * L.dpr));
    }
    ctx.setTransform(L.dpr, 0, 0, L.dpr, 0, 0);
    if (!intro) {
      if (lens.s > 0.01) drawLens();
      drawHover(t);
      drawRipples(t);
      if (mouse.in) drawCursor();
    }
    moveTip();
    if (more || hover >= 0) raf = requestAnimationFrame(frame);
  }

  function kick() {
    if (!raf) raf = requestAnimationFrame(frame);
  }

  // ---- 見出しの数値
  const hudV = root.querySelector(".hud .v");
  const hudS = root.querySelector(".hud .s");
  const m = /^([\d.]+)%$/.exec(data.reach || "");
  const target = m ? parseFloat(m[1]) : null;
  const digits = m && m[1].includes(".") ? m[1].split(".")[1].length : 0;
  function setReach(text) {
    const mm = /^(.*?)(%.*)$/.exec(text);
    hudV.innerHTML = mm ? `${esc(mm[1])}<small>${esc(mm[2])}</small>` : esc(text);
  }
  function countUp(p) {
    if (target === null) return;
    setReach(`${(target * easeOut(p)).toFixed(digits)}%`);
  }
  setReach(data.reach || "0%");
  hudS.textContent = `世界人口${data.total}のうち、話が通じる人${data.reached}`;

  // ---- ツールチップ
  function setHover(idx) {
    if (idx === hover) return;
    hover = idx;
    const c = idx >= 0 ? C[codes[idx]] : null;
    if (c) {
      tip.innerHTML = tipHTML(c);
      tipPos.w = tip.offsetWidth;
      tipPos.h = tip.offsetHeight;
      if (!tip.classList.contains("on")) {
        tipPos.x = mouse.x + 18;
        tipPos.y = mouse.y + 18;
      }
      tip.classList.add("on");
      if (!reduce) ripples.push({ x: mouse.x, y: mouse.y, t0: performance.now() });
    } else {
      tip.classList.remove("on");
    }
  }
  function moveTip() {
    if (!tip.classList.contains("on")) return;
    let tx = mouse.x + 18, ty = mouse.y + 18;
    if (tx + tipPos.w > L.w - 8) tx = mouse.x - 18 - tipPos.w;
    if (ty + tipPos.h > L.h - 8) ty = Math.max(8, L.h - 8 - tipPos.h);
    const a = reduce ? 1 : 0.2;
    tipPos.x += (tx - tipPos.x) * a;
    tipPos.y += (ty - tipPos.y) * a;
    tip.style.transform = `translate(${tipPos.x.toFixed(1)}px, ${tipPos.y.toFixed(1)}px)`;
  }

  // ---- カーソルの下の国（もとの格子で最も近い点）
  //      バチカンなど 1 点だけの小さな国は、その点のすぐ上にあるとき（島国は周りに国が無いとき）に選ぶ
  function hit(x, y) {
    const gxp = (x - par.x - L.x0) / L.unit;
    const gyp = (y - par.y - L.y0) / L.unit;
    const r0 = Math.round((gyp - 0.5) / ROW);
    let best = -1, bd = 0.95, small = -1, sd = 0.95;
    for (let r = r0 - 1; r <= r0 + 1; r++) {
      if (r < 0 || r >= rows) continue;
      const cc = Math.round(gxp - 0.5 - (r & 1) * 0.5);
      for (let c = cc - 1; c <= cc + 1; c++) {
        if (c < 0 || c >= cols) continue;
        const i = cell[r * cols + c];
        if (i < 0) continue;
        const d = Math.hypot(gx[i] - gxp, gy[i] - gyp);
        if (tiny.has(ci[i])) {
          if (d < sd) {
            sd = d;
            small = ci[i];
          }
        } else if (d < bd) {
          bd = d;
          best = ci[i];
        }
      }
    }
    return small >= 0 && (sd < 0.32 || best < 0) ? small : best;
  }

  const onMove = (e) => {
    const rect = canvas.getBoundingClientRect();
    mouse.x = e.clientX - rect.left;
    mouse.y = e.clientY - rect.top;
    if (!mouse.in) {
      mouse.in = true;
      if (!mouse.seen || lens.s < 0.05) {
        lens.x = mouse.x;
        lens.y = mouse.y;
      }
      mouse.seen = true;
    }
    if (!intro) setHover(hit(mouse.x, mouse.y));
    kick();
  };
  const onLeave = () => {
    mouse.in = false;
    setHover(-1);
    kick();
  };
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerdown", onMove);
  canvas.addEventListener("pointerleave", onLeave);
  const ro = new ResizeObserver(() => {
    if (layout()) kick();
  });
  ro.observe(root);

  layout();
  if (fresh && !reduce && L.w) {
    const [ox, oy] = originPoint();
    intro = {
      x: ox, y: oy, t0: performance.now(),
      max: Math.max(Math.hypot(ox, oy), Math.hypot(L.w - ox, oy), Math.hypot(ox, L.h - oy), Math.hypot(L.w - ox, L.h - oy)),
    };
    countUp(0);
  }
  kick();

  S.cleanup = () => {
    canvas.removeEventListener("pointermove", onMove);
    canvas.removeEventListener("pointerdown", onMove);
    canvas.removeEventListener("pointerleave", onLeave);
    ro.disconnect();
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    S.cleanup = null;
  };
  return () => S.cleanup && S.cleanup();
}

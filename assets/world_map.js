// Babel-Distillery — ホーム画面の点描世界地図（Streamlit components v2）
//
// data = { dots: {cols, rows, codes, runs, tiny}, borders: [[a, b, dashed, deltas], ...],
//          countries: {CC: {n, w, r, pop, reach, rows, more}}, langs: [[name, level, stage], ...],
//          reach, reached, total, origin, fill }
//
// 演出と操作
//   - 最初の表示: 主言語の国から波が広がって世界が現れる
//   - 国にカーソルを合わせると、その国が浮き上がり（元の場所は影になる）、国境が光り、波紋が出る。
//     詳細のパネルは、浮いた国に重ならない位置に出して引き出し線でつなぐ
//   - ホイールでカーソルの位置を中心に拡大・縮小、ドラッグで移動、ダブルクリックで拡大。
//     全体表示のときに下へスクロールすると、ページがスクロールする
//   - fill: 画面の下端までの高さに広げる。右上のボタンで拡大・縮小・全体表示・全画面

const ROW = Math.sqrt(3) / 2;
const PAD_X = 0.018;        // 地図の左右の余白（幅に対する割合）
const PAD_Y = 0.06;         // 上下の余白（高さに対する割合）
const ZMAX = 8;             // 最大の拡大率（点の間隔より細かくは見えないので、小さな国を確かめられる程度まで）
const LIFT = 6;             // 浮き上がる高さ（CSS px）
const INTRO_MS = 2300;
const GAP = 26;             // 浮いた国と詳細パネルの間隔（CSS px）
const BG = "#0a0a0a";

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const tone = (w) => 0.15 + 0.85 * Math.pow(clamp(w, 0, 1), 0.85);
const gray = (v) => {
  const g = Math.round(clamp(v, 0, 1) * 255);
  return `rgb(${g},${g},${g})`;
};
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const easeOut = (p) => 1 - Math.pow(1 - p, 3);
const easeInOut = (p) => 0.5 - Math.cos(Math.PI * p) / 2;
const segs = (level) =>
  [0, 1, 2, 3, 4].map((i) => `<s><i style="width:${clamp(level - i, 0, 1) * 100}%"></i></s>`).join("");

const ICON_FS = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4"/></svg>`;
const ICON_EXIT = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 2v4H2M14 6h-4V2M10 14v-4h4M2 10h4v4"/></svg>`;

function skeleton(parent) {
  const root = document.createElement("div");
  root.className = "wm";
  root.innerHTML = `
    <canvas></canvas>
    <div class="langs"></div>
    <div class="ctl">
      <span class="zl"></span>
      <button class="zin" type="button">+</button>
      <button class="zout" type="button">−</button>
      <button class="zfit" type="button"></button>
      <button class="fs" type="button"></button>
    </div>
    <div class="hud"><div class="k">World reach</div><div class="v"></div><div class="s"></div></div>
    <div class="legend"><div class="hint"></div>
      <div class="sc"><span class="s0"></span>${"<i></i>".repeat(6)}<span class="s1"></span></div></div>
    <div class="tip"></div>`;
  parent.appendChild(root);
  root.querySelectorAll(".legend i").forEach((el, i) => (el.style.background = gray(tone(i / 5))));
  return root;
}

// 表示言語の文言（Python 側から data.t で渡す。無ければ英語）
const TEXT = {
  zoom_in: "Zoom in", zoom_out: "Zoom out", fit: "World", fit_title: "Show the whole world",
  hint: "Scroll to zoom · drag to move", none: "Unexplored", full: "Mastered",
  more: "+{n} more languages", foot: "Population {pop} · reachable {reach}",
  hud: "{reached} of the world's {total} people", fs: "Full screen", fs_exit: "Back",
  fs_title: "Show the map full screen", fs_exit_title: "Exit full screen (Esc)",
};
let T = TEXT;
const fmt = (s, v) => String(s).replace(/\{(\w+)\}/g, (_, k) => (k in v ? v[k] : ""));

function tipHTML(c) {
  const rows = c.rows
    .map(([name, pct, level, status]) =>
      `<div class="r"><div><div class="n">${esc(name)}</div><div class="st">${esc(status)}</div></div>
        <div class="p">${esc(pct)}</div><div class="g">${segs(level)}</div></div>`)
    .join("");
  const more = c.more > 0 ? `<div class="more">${esc(fmt(T.more, { n: c.more }))}</div>` : "";
  return `<div class="h"><b>${esc(c.n)}</b><span>${esc(c.r)}</span></div>
    <div class="bar"><i style="width:${(c.w * 100).toFixed(1)}%"></i></div>
    ${rows}${more}
    <div class="f">${esc(fmt(T.foot, { pop: c.pop, reach: c.reach }))}</div>`;
}

export default function (component) {
  const { data, parentElement } = component;
  if (!data || !data.dots) return;

  let root = parentElement.querySelector(".wm");
  const fresh = !root;
  if (fresh) root = skeleton(parentElement);
  T = Object.assign({}, TEXT, data.t || {});
  root.querySelector(".zin").title = T.zoom_in;
  root.querySelector(".zout").title = T.zoom_out;
  root.querySelector(".zfit").title = T.fit_title;
  root.querySelector(".zfit").textContent = T.fit;
  root.querySelector(".legend .hint").textContent = T.hint;
  root.querySelector(".legend .s0").textContent = T.none;
  root.querySelector(".legend .s1").textContent = T.full;
  const S = root.__wm || (root.__wm = {});
  if (S.cleanup) S.cleanup();

  const canvas = root.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const tip = root.querySelector(".tip");
  const fsBtn = root.querySelector(".fs");
  const zl = root.querySelector(".zl");
  const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---- 点の配置（六角格子のランレングスを展開。gx, gy は格子単位）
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
  // 国ごとの範囲（格子単位）
  const cbb = members.map((list) => {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const i of list) {
      x0 = Math.min(x0, gx[i]); x1 = Math.max(x1, gx[i]);
      y0 = Math.min(y0, gy[i]); y1 = Math.max(y1, gy[i]);
    }
    return [x0, y0, x1, y1];
  });

  // ---- 国境線（0.1 単位の差分を格子単位の座標に戻す）
  const borders = (data.borders || []).map(([a, b, dashed, enc]) => {
    const pts = new Float32Array(enc.length);
    let x = 0, y = 0, x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0; i < enc.length; i += 2) {
      x += enc[i];
      y += enc[i + 1];
      pts[i] = x / 10;
      pts[i + 1] = y / 10;
      x0 = Math.min(x0, pts[i]); x1 = Math.max(x1, pts[i]);
      y0 = Math.min(y0, pts[i + 1]); y1 = Math.max(y1, pts[i + 1]);
    }
    return { a, b, dashed: !!dashed, pts, bb: [x0, y0, x1, y1] };
  });
  const bordersOf = codes.map(() => []);
  borders.forEach((bd, i) => {
    if (bd.a >= 0) bordersOf[bd.a].push(i);
    if (bd.b >= 0 && bd.b !== bd.a) bordersOf[bd.b].push(i);
  });

  // ---- 大きさ: fill なら画面の下端まで、そうでなければ地図の縦横比
  //      ページの先頭からの位置（スクロール量を足す）を測り、高さ = 100vh − その位置
  function scrollTopOf(el) {
    let node = el;
    while (node) {
      node = node.parentNode || node.host;
      if (!node || node === document) break;
      if (node.nodeType === 1) {
        const oy = getComputedStyle(node).overflowY;
        if ((oy === "auto" || oy === "scroll") && node.scrollHeight > node.clientHeight) return node.scrollTop;
      }
    }
    return window.scrollY || 0;
  }
  function fitHeight() {
    if (!data.fill || document.fullscreenElement) return;
    const top = Math.max(0, Math.round(root.getBoundingClientRect().top + scrollTopOf(root)));
    const v = `${top + 14}px`;
    if (root.style.getPropertyValue("--wm-top") !== v) root.style.setProperty("--wm-top", v);
  }
  if (data.fill) {
    root.classList.add("fill");
    root.style.aspectRatio = "";
    fitHeight();
  } else {
    root.classList.remove("fill");
    root.style.aspectRatio = `1 / ${((1 - 2 * PAD_X) * H) / W / (1 - 2 * PAD_Y)}`;
  }

  // ---- 表示の状態
  //   L: 全体表示（拡大率 1）のときの配置。V: いまの表示（基準の座標 × z + t が画面の座標）
  const L = { w: 0, h: 0, unit: 1, x0: 0, y0: 0, dpr: 1 };
  const V = { z: 1, tx: 0, ty: 0 };
  const Z = { target: 1, ax: 0, ay: 0, bx: 0, by: 0 };  // 拡大・縮小のアニメーション（ax, ay を固定点にする）
  const mouse = { x: 0, y: 0, in: false };
  const tipPos = { x: 0, y: 0, w: 0, h: 0, side: "" };
  const lifts = new Map();  // 国 → 浮き上がりの度合い（0〜1）
  let hover = -1;
  let ripples = [];
  let raf = 0;
  let intro = null;
  let drag = null;
  let staticDirty = true;
  const staticCanvas = document.createElement("canvas");
  const sctx = staticCanvas.getContext("2d");

  const baseX = (g) => L.x0 + g * L.unit;  // 格子単位 → 全体表示の座標
  const baseY = (g) => L.y0 + g * L.unit;
  const SX = (g) => baseX(g) * V.z + V.tx;  // 格子単位 → いまの画面の座標
  const SY = (g) => baseY(g) * V.z + V.ty;
  const radius = (w) => L.unit * Math.pow(V.z, 0.8) * (0.32 + 0.12 * w);

  function clampView(z, tx, ty) {
    // 地図の端が、全体表示のときの余白より内側に入り込まないようにする
    const lo = L.w - L.x0 - (L.x0 + W * L.unit) * z, hi = L.x0 - L.x0 * z;
    const loY = L.h - L.y0 - (L.y0 + H * L.unit) * z, hiY = L.y0 - L.y0 * z;
    return [lo > hi ? (lo + hi) / 2 : clamp(tx, lo, hi), loY > hiY ? (loY + hiY) / 2 : clamp(ty, loY, hiY)];
  }
  function setView(z, tx, ty) {
    [tx, ty] = clampView(z, tx, ty);
    if (z !== V.z || tx !== V.tx || ty !== V.ty) {
      V.z = z;
      V.tx = tx;
      V.ty = ty;
      staticDirty = true;
      // 再実行（rerun）や大きさの変更のあとも同じ場所を表示できるように、中心の格子座標を覚えておく
      S.view = { z, cgx: ((L.w / 2 - tx) / z - L.x0) / L.unit, cgy: ((L.h / 2 - ty) / z - L.y0) / L.unit };
    }
  }
  function zoomTo(z2, ax, ay) {
    Z.target = clamp(z2, 1, ZMAX);
    Z.ax = ax;
    Z.ay = ay;
    Z.bx = (ax - V.tx) / V.z;
    Z.by = (ay - V.ty) / V.z;
    if (reduce) {
      setView(Z.target, ax - Z.bx * Z.target, ay - Z.by * Z.target);
    }
    kick();
  }
  function animateView() {
    if (drag || Math.abs(Math.log(Z.target / V.z)) < 0.002) {
      if (!drag && V.z !== Z.target) setView(Z.target, Z.ax - Z.bx * Z.target, Z.ay - Z.by * Z.target);
      return false;
    }
    const z = Math.exp(Math.log(V.z) + (Math.log(Z.target) - Math.log(V.z)) * 0.22);
    setView(z, Z.ax - Z.bx * z, Z.ay - Z.by * z);
    return true;
  }

  function layout() {
    const w = root.clientWidth;
    const h = root.clientHeight;
    if (!w || !h) return false;
    const keep = S.view;
    L.w = w;
    L.h = h;
    L.dpr = Math.min(2, window.devicePixelRatio || 1);
    L.unit = Math.min((w * (1 - 2 * PAD_X)) / W, (h * (1 - 2 * PAD_Y)) / H);
    L.x0 = (w - W * L.unit) / 2;
    L.y0 = (h - H * L.unit) / 2;
    for (const cv of [canvas, staticCanvas]) {
      cv.width = Math.round(w * L.dpr);
      cv.height = Math.round(h * L.dpr);
    }
    // 拡大率と中心の位置はそのまま（全画面の切り替えなど）
    const z = keep ? clamp(keep.z, 1, ZMAX) : 1;
    V.z = NaN;  // setView に必ず反映させる
    setView(z, keep ? w / 2 - baseX(keep.cgx) * z : 0, keep ? h / 2 - baseY(keep.cgy) * z : 0);
    Z.target = V.z;
    renderStatic();
    if (tip.classList.contains("on")) {
      tipPos.w = tip.offsetWidth;
      tipPos.h = tip.offsetHeight;
    }
    return true;
  }

  // ---- 国境線
  function borderPath(c, bd, dy = 0) {
    const p = bd.pts;
    c.moveTo(SX(p[0]), SY(p[1]) + dy);
    for (let i = 2; i < p.length; i += 2) c.lineTo(SX(p[i]), SY(p[i + 1]) + dy);
  }
  const visible = (bb, m = 0) =>
    SX(bb[2]) > -m && SX(bb[0]) < L.w + m && SY(bb[3]) > -m && SY(bb[1]) < L.h + m;

  // ---- 静止画（いまの表示の点と国境）。表示が変わったときだけ描き直す
  function renderStatic() {
    staticDirty = false;
    const c = sctx;
    c.setTransform(L.dpr, 0, 0, L.dpr, 0, 0);
    c.fillStyle = BG;
    c.fillRect(0, 0, L.w, L.h);
    members.forEach((list, idx) => {
      if (!list.length) return;
      const w = wv[idx];
      const r = radius(w);
      if (!visible(cbb[idx], r + 2)) return;
      c.fillStyle = gray(tone(w));
      c.beginPath();
      for (const i of list) {
        const x = SX(gx[i]), y = SY(gy[i]);
        if (x < -r || y < -r || x > L.w + r || y > L.h + r) continue;
        c.moveTo(x + r, y);
        c.arc(x, y, r, 0, Math.PI * 2);
      }
      c.fill();
    });
    // 拡大したときは、1 点だけの小さな国（バチカン、ルクセンブルクなど）を輪で囲んで見分けやすくする
    if (V.z >= 2) {
      c.strokeStyle = `rgba(255,255,255,${clamp((V.z - 2) / 2, 0, 1) * 0.45})`;
      c.lineWidth = 1;
      c.beginPath();
      for (const idx of tiny) {
        for (const i of members[idx]) {
          const x = SX(gx[i]), y = SY(gy[i]), r = radius(wv[idx]) + 2.5;
          if (x < -r || y < -r || x > L.w + r || y > L.h + r) continue;
          c.moveTo(x + r, y);
          c.arc(x, y, r, 0, Math.PI * 2);
        }
      }
      c.stroke();
    }
    // 国と国の間に細い隙間（黒）を入れ、その上に細い線。係争中・暫定の境界は破線
    const shown = borders.filter((bd) => visible(bd.bb, 4));
    const lw = clamp(L.unit * Math.sqrt(V.z) * 0.22, 0.6, 1.3);
    c.lineJoin = "round";
    c.lineCap = "round";
    c.setLineDash([]);
    c.strokeStyle = BG;
    c.lineWidth = lw + clamp(L.unit * Math.sqrt(V.z) * 0.5, 1.2, 3.2);
    c.beginPath();
    for (const bd of shown) borderPath(c, bd);
    c.stroke();
    c.strokeStyle = "rgba(255,255,255,0.3)";
    c.lineWidth = lw;
    for (const dashed of [false, true]) {
      c.setLineDash(dashed ? [2.2, 2.6] : []);
      c.beginPath();
      for (const bd of shown) if (bd.dashed === dashed) borderPath(c, bd);
      c.stroke();
    }
    c.setLineDash([]);
  }

  // ---- カーソルを合わせた国を浮かせる（元の場所は暗くして影にする）
  function updateLifts() {
    if (hover >= 0 && !lifts.has(hover)) lifts.set(hover, 0);
    for (const [idx, t] of lifts) {
      const target = idx === hover ? 1 : 0;
      const nt = reduce ? target : t + (target - t) * 0.2;
      if (target === 0 && nt < 0.01) lifts.delete(idx);
      else lifts.set(idx, nt);
    }
  }
  function dotsPath(list, r, dy) {
    ctx.beginPath();
    for (const i of list) {
      const x = SX(gx[i]), y = SY(gy[i]) + dy;
      if (x < -r || y < -r || x > L.w + r || y > L.h + r) continue;
      ctx.moveTo(x + r, y);
      ctx.arc(x, y, r, 0, Math.PI * 2);
    }
  }
  function liftOf(t, time) {
    return (LIFT + (reduce ? 0 : 1.5 * Math.sin(time / 520))) * t;
  }
  function drawLifts(time) {
    updateLifts();
    const order = [...lifts.entries()].sort((a, b) => a[1] - b[1]);
    for (const [idx, t] of order) {  // 影（元の場所）
      const w = wv[idx];
      ctx.fillStyle = gray(tone(w) * (1 - 0.75 * t));
      dotsPath(members[idx], radius(w) + 0.6, 0);
      ctx.fill();
    }
    for (const [idx, t] of order) {  // 浮いた国
      const w = wv[idx];
      const b = tone(w);
      const dy = -liftOf(t, time);
      ctx.save();
      ctx.shadowColor = `rgba(255,255,255,${0.3 * t})`;
      ctx.shadowBlur = 14 * t;
      ctx.fillStyle = gray(b + (1 - b) * 0.42 * t);
      dotsPath(members[idx], radius(Math.max(w, 0.3)) * (1 + 0.2 * t), dy);
      ctx.fill();
      ctx.restore();
      const own = bordersOf[idx];
      if (own.length) {
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        ctx.strokeStyle = `rgba(255,255,255,${0.85 * t})`;
        ctx.lineWidth = 1.3;
        ctx.beginPath();
        for (const i of own) borderPath(ctx, borders[i], dy);
        ctx.stroke();
      }
    }
  }

  function drawRipples(t) {
    ripples = ripples.filter((rp) => t - rp.t0 < 760);
    for (const rp of ripples) {
      const p = (t - rp.t0) / 760;
      ctx.strokeStyle = `rgba(255,255,255,${0.4 * (1 - p)})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(rp.x, rp.y, 5 + 60 * easeOut(p), 0, Math.PI * 2);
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

  // ---- 詳細パネル: 浮いた国の外側（右 → 左 → 下 → 上、どこにも入らなければカーソルから遠い隅）
  function countryRect(idx) {
    const [x0, y0, x1, y1] = cbb[idx];
    const r = radius(1) * 1.3;
    return [clamp(SX(x0) - r, 0, L.w), clamp(SY(y0) - r - LIFT - 2, 0, L.h),
      clamp(SX(x1) + r, 0, L.w), clamp(SY(y1) + r, 0, L.h)];
  }
  function moveTip(jump = false) {
    if (!tip.classList.contains("on") || hover < 0 || !tipPos.w) return;
    const [bx0, by0, bx1, by1] = countryRect(hover);
    const w = tipPos.w, h = tipPos.h, pad = 12;
    const yMid = clamp(mouse.y - h / 2, pad, Math.max(pad, L.h - h - pad));
    const xMid = clamp(mouse.x - w / 2, pad, Math.max(pad, L.w - w - pad));
    const cands = {
      r: [bx1 + GAP, yMid, bx1 + GAP + w <= L.w - pad],
      l: [bx0 - GAP - w, yMid, bx0 - GAP - w >= pad],
      b: [xMid, by1 + GAP, by1 + GAP + h <= L.h - pad],
      t: [xMid, by0 - GAP - h, by0 - GAP - h >= pad],
    };
    let side = tipPos.side in cands && cands[tipPos.side][2] ? tipPos.side : "";
    if (!side) {
      const pref = mouse.x < L.w * 0.6 ? ["r", "l", "b", "t"] : ["l", "r", "b", "t"];
      side = pref.find((s) => cands[s][2]) || "c";
    }
    let tx, ty;
    if (side === "c") {
      const corners = [[pad, pad], [L.w - w - pad, pad], [pad, L.h - h - pad], [L.w - w - pad, L.h - h - pad]];
      [tx, ty] = corners.reduce((best, p) =>
        Math.hypot(p[0] + w / 2 - mouse.x, p[1] + h / 2 - mouse.y) >
        Math.hypot(best[0] + w / 2 - mouse.x, best[1] + h / 2 - mouse.y) ? p : best);
    } else {
      [tx, ty] = cands[side];
    }
    tipPos.side = side;
    const a = jump || reduce ? 1 : 0.22;
    tipPos.x += (tx - tipPos.x) * a;
    tipPos.y += (ty - tipPos.y) * a;
    tip.style.transform = `translate(${tipPos.x.toFixed(1)}px, ${tipPos.y.toFixed(1)}px)`;
  }
  function drawLeader() {
    if (!tip.classList.contains("on") || !tipPos.w || !mouse.in || drag) return;
    const ex = clamp(mouse.x, tipPos.x, tipPos.x + tipPos.w);
    const ey = clamp(mouse.y, tipPos.y + 14, tipPos.y + tipPos.h - 14);
    const d = Math.hypot(ex - mouse.x, ey - mouse.y);
    if (d < 12) return;
    const ux = (ex - mouse.x) / d, uy = (ey - mouse.y) / d;
    ctx.strokeStyle = "rgba(255,255,255,.36)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(mouse.x + ux * 8, mouse.y + uy * 8);
    ctx.lineTo(ex, ey);
    ctx.stroke();
  }

  function originPoint() {
    const idx = codes.indexOf(data.origin);
    const list = idx >= 0 ? members[idx] : [];
    if (!list.length) return [L.w / 2, L.h / 2];
    let sx = 0, sy = 0;
    for (const i of list) {
      sx += SX(gx[i]);
      sy += SY(gy[i]);
    }
    return [sx / list.length, sy / list.length];
  }

  // ---- 1 フレーム
  function frame(t) {
    raf = 0;
    if (!L.w && !layout()) return;
    const moving = animateView();
    if (staticDirty) renderStatic();
    zl.textContent = V.z > 1.02 ? `×${V.z.toFixed(1)}` : "";

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = BG;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    let more = moving || lifts.size > 0 || ripples.length > 0 || mouse.in;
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
      ctx.drawImage(staticCanvas, 0, 0);
      ctx.setTransform(L.dpr, 0, 0, L.dpr, 0, 0);
      drawLifts(t);
      drawRipples(t);
      moveTip();
      drawLeader();
      if (mouse.in && !drag) drawCursor();
    }
    if (more) raf = requestAnimationFrame(frame);
  }

  function kick() {
    if (!raf) raf = requestAnimationFrame(frame);
  }

  // ---- 見出しの数値と、言語ごとの到達度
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
  hudS.textContent = fmt(T.hud, { total: data.total, reached: data.reached });
  root.querySelector(".langs").innerHTML = (data.langs || [])
    .map(([name, level, stage]) =>
      `<div class="l"><span class="n">${esc(name)}</span><span class="g">${segs(level)}</span><span class="s">${esc(stage)}</span></div>`)
    .join("");

  function setHover(idx) {
    if (idx === hover) return;
    hover = idx;
    const c = idx >= 0 ? C[codes[idx]] : null;
    if (c) {
      const appear = !tip.classList.contains("on");
      tip.innerHTML = tipHTML(c);
      tipPos.w = tip.offsetWidth;
      tipPos.h = tip.offsetHeight;
      tip.classList.add("on");
      if (appear) tipPos.side = "";
      moveTip(appear);
      if (!reduce) ripples.push({ x: mouse.x, y: mouse.y, t0: performance.now() });
    } else {
      tip.classList.remove("on");
    }
  }

  // ---- カーソルの下の国（もとの格子で最も近い点）
  //      バチカンなど 1 点だけの小さな国は、その点の上にあるとき（島国は周りに国が無いとき）に選ぶ。
  //      点の上とみなす範囲は、拡大するほど画面上で広くなる（最大 0.6 格子）
  function hit(x, y) {
    const gxp = ((x - V.tx) / V.z - L.x0) / L.unit;
    const gyp = ((y - V.ty) / V.z - L.y0) / L.unit;
    const r0 = Math.round((gyp - 0.5) / ROW);
    const near = clamp(10 / (L.unit * V.z), 0.32, 0.6);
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
    return small >= 0 && (sd < near || best < 0) ? small : best;
  }

  // ---- マウス: 移動・ドラッグ・ホイール・ダブルクリック
  const local = (e) => {
    const rect = canvas.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top];
  };
  const onMove = (e) => {
    [mouse.x, mouse.y] = local(e);
    mouse.in = true;
    if (drag) {
      const dx = mouse.x - drag.x, dy = mouse.y - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      Z.target = V.z;
      setView(V.z, drag.tx + dx, drag.ty + dy);
      if (drag.moved) setHover(-1);
    } else if (!intro) {
      setHover(hit(mouse.x, mouse.y));
    }
    kick();
  };
  const onDown = (e) => {
    if (e.button !== 0) return;
    [mouse.x, mouse.y] = local(e);
    if (V.z > 1.001 && !intro) {
      drag = { x: mouse.x, y: mouse.y, tx: V.tx, ty: V.ty, moved: false };
      canvas.setPointerCapture(e.pointerId);
      canvas.classList.add("dragging");
    }
  };
  const onUp = (e) => {
    if (!drag) return;
    drag = null;
    canvas.classList.remove("dragging");
    if (canvas.hasPointerCapture(e.pointerId)) canvas.releasePointerCapture(e.pointerId);
    setHover(hit(mouse.x, mouse.y));
    kick();
  };
  const onLeave = () => {
    if (drag) return;
    mouse.in = false;
    setHover(-1);
    kick();
  };
  // ホイールの勢い（慣性スクロール）で、拡大・縮小とページのスクロールが入れ替わらないようにする。
  // 拡大・縮小の操作が続いているあいだ（最後のホイールから WHEEL_HOLD ms 以内）はページをスクロールさせず、
  // ページのスクロールが続いているあいだは地図を拡大・縮小しない。
  const WHEEL_HOLD = 450;
  const WH = S.wheel || (S.wheel = { zoom: 0, page: 0 });
  const onAnyWheel = (e) => {
    if (!e.composedPath().includes(canvas)) WH.page = performance.now();
  };
  const onWheel = (e) => {
    if (intro) return;
    const now = performance.now();
    if (now - WH.page < WHEEL_HOLD && now - WH.zoom >= WHEEL_HOLD) {
      WH.page = now;  // ページのスクロールの続き
      return;
    }
    [mouse.x, mouse.y] = local(e);
    const unit = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 400 : 1;
    const dy = e.deltaY * unit;
    if (dy > 0 && Z.target <= 1.001) {  // 全体表示でさらに縮小
      if (now - WH.zoom < WHEEL_HOLD) {  // 縮小の勢いが残っている → 受け流す
        e.preventDefault();
        WH.zoom = now;
        return;
      }
      WH.page = now;  // ページのスクロールに任せる
      return;
    }
    e.preventDefault();
    WH.zoom = now;
    zoomTo(Z.target * Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0022)), mouse.x, mouse.y);
  };
  const onDbl = (e) => {
    if (intro) return;
    [mouse.x, mouse.y] = local(e);
    zoomTo(Z.target >= ZMAX * 0.99 ? 1 : Z.target * 2.2, mouse.x, mouse.y);
  };
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("pointercancel", onUp);
  canvas.addEventListener("pointerleave", onLeave);
  canvas.addEventListener("wheel", onWheel, { passive: false });
  window.addEventListener("wheel", onAnyWheel, { passive: true, capture: true });
  canvas.addEventListener("dblclick", onDbl);
  root.querySelector(".zin").onclick = () => zoomTo(Z.target * 1.8, L.w / 2, L.h / 2);
  root.querySelector(".zout").onclick = () => zoomTo(Z.target / 1.8, L.w / 2, L.h / 2);
  root.querySelector(".zfit").onclick = () => zoomTo(1, L.w / 2, L.h / 2);
  const ro = new ResizeObserver(() => {
    if (layout()) kick();
  });
  ro.observe(root);
  window.addEventListener("resize", fitHeight);

  // ---- 全画面
  const isFull = () => !!document.fullscreenElement && (root.getRootNode().fullscreenElement || document.fullscreenElement) === root;
  function syncFs() {
    const full = isFull();
    fsBtn.innerHTML = full ? `${ICON_EXIT}<span>${esc(T.fs_exit)}</span>` : `${ICON_FS}<span>${esc(T.fs)}</span>`;
    fsBtn.title = full ? T.fs_exit_title : T.fs_title;
  }
  fsBtn.onclick = () => {
    if (isFull()) document.exitFullscreen();
    else if (root.requestFullscreen) root.requestFullscreen().catch(() => {});
  };
  fsBtn.hidden = !document.fullscreenEnabled;
  document.addEventListener("fullscreenchange", syncFs);
  syncFs();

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
    canvas.removeEventListener("pointerdown", onDown);
    canvas.removeEventListener("pointerup", onUp);
    canvas.removeEventListener("pointercancel", onUp);
    canvas.removeEventListener("pointerleave", onLeave);
    canvas.removeEventListener("wheel", onWheel);
    window.removeEventListener("wheel", onAnyWheel, { capture: true });
    canvas.removeEventListener("dblclick", onDbl);
    document.removeEventListener("fullscreenchange", syncFs);
    window.removeEventListener("resize", fitHeight);
    ro.disconnect();
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    S.cleanup = null;
  };
  return () => S.cleanup && S.cleanup();
}

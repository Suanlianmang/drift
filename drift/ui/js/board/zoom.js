// board/zoom.js — pure view math for the variant board. No DOM, no clock, no rAF.
// View {x, y, s}: screen = world * s + (x, y). Viewport {l, t, r, b} in screen px.
// Rect {x0, y0, x1, y1} in world px. Duration and curve live in tokens.css.

export const MIN_SCALE = 0.05;
export const MAX_SCALE = 4;

function need(ok, msg) {
  if (!ok) throw new Error(msg);
}

function finite(...nums) {
  need(nums.every(Number.isFinite), `non-finite input: ${nums}`);
}

function checkView(v) {
  finite(v.x, v.y, v.s);
  need(v.s > 0, `scale must be positive: ${v.s}`);
}

export function cubicBezier(x1, y1, x2, y2) {
  finite(x1, y1, x2, y2);
  need(x1 >= 0 && x1 <= 1 && x2 >= 0 && x2 <= 1, "cubic-bezier x values must be in [0, 1]");
  const at = (a, b, t) => 3 * (1 - t) * (1 - t) * t * a + 3 * (1 - t) * t * t * b + t * t * t;
  const slope = (a, b, t) => 3 * (1 - t) * (1 - t) * a + 6 * (1 - t) * t * (b - a) + 3 * t * t * (1 - b);
  return (p) => {
    finite(p);
    if (p <= 0) return 0;
    if (p >= 1) return 1;
    let t = p;
    for (let i = 0; i < 8; i++) {
      const err = at(x1, x2, t) - p;
      if (Math.abs(err) < 1e-7) return at(y1, y2, t);
      const d = slope(x1, x2, t);
      if (Math.abs(d) < 1e-6) break;
      t -= err / d;
    }
    let lo = 0;
    let hi = 1;
    t = p;
    for (let i = 0; i < 60; i++) {
      if (at(x1, x2, t) < p) lo = t; else hi = t;
      t = (lo + hi) / 2;
    }
    return at(y1, y2, t);
  };
}

export function parseCubicBezier(css) {
  const m = /^cubic-bezier\(\s*([^,()]+),([^,()]+),([^,()]+),([^,()]+)\)$/.exec(String(css).trim());
  need(m, `not a cubic-bezier(): ${css}`);
  const nums = m.slice(1).map((v) => (v.trim() === "" ? NaN : Number(v)));
  need(nums.every(Number.isFinite), `bad cubic-bezier numbers: ${css}`);
  return nums;
}

export function parseDurationMs(css) {
  const m = /^\s*([0-9]*\.?[0-9]+)(ms|s)\s*$/.exec(String(css));
  need(m, `not a duration: ${css}`);
  const ms = Number(m[1]) * (m[2] === "s" ? 1000 : 1);
  need(Number.isFinite(ms) && ms >= 0, `bad duration: ${css}`);
  return ms;
}

export function clampScale(s, min = MIN_SCALE, max = MAX_SCALE) {
  finite(s, min, max);
  return Math.min(max, Math.max(min, s));
}

function checkRect(r) {
  finite(r.x0, r.y0, r.x1, r.y1);
}

function checkViewport(v) {
  finite(v.l, v.t, v.r, v.b);
}

// Scale s with the rect centre on the viewport centre.
function centred(rect, viewport, s) {
  return {
    x: (viewport.l + viewport.r) / 2 - ((rect.x0 + rect.x1) / 2) * s,
    y: (viewport.t + viewport.b) / 2 - ((rect.y0 + rect.y1) / 2) * s,
    s,
  };
}

export function fitView(rect, viewport, pad = 48) {
  checkRect(rect);
  checkViewport(viewport);
  finite(pad);
  const vw = viewport.r - viewport.l;
  const vh = viewport.b - viewport.t;
  const rw = rect.x1 - rect.x0;
  const rh = rect.y1 - rect.y0;
  need(rw > 0 && rh > 0, "rect must have positive size");
  need(vw > 2 * pad && vh > 2 * pad, `viewport too small for padding: ${vw}x${vh}`);
  const s = clampScale(Math.min((vw - 2 * pad) / rw, (vh - 2 * pad) / rh, 1));
  return centred(rect, viewport, s);
}

export function centreView(rect, viewport, s, current) {
  checkViewport(viewport);
  checkView(current);
  const ns = clampScale(s);
  if (rect) {
    checkRect(rect);
    return centred(rect, viewport, ns);
  }
  const cx = (viewport.l + viewport.r) / 2;
  const cy = (viewport.t + viewport.b) / 2;
  const wx = (cx - current.x) / current.s;
  const wy = (cy - current.y) / current.s;
  return { x: cx - wx * ns, y: cy - wy * ns, s: ns };
}

export function zoomAt(view, px, py, factor) {
  checkView(view);
  finite(px, py, factor);
  need(factor > 0, `factor must be positive: ${factor}`);
  const ns = clampScale(view.s * factor);
  const wx = (px - view.x) / view.s;
  const wy = (py - view.y) / view.s;
  return { x: px - wx * ns, y: py - wy * ns, s: ns };
}

export function panBy(view, dx, dy) {
  checkView(view);
  finite(dx, dy);
  return { x: view.x + dx, y: view.y + dy, s: view.s };
}

export function tweenAt(from, to, elapsedMs, durationMs, ease) {
  checkView(from);
  checkView(to);
  finite(elapsedMs, durationMs);
  if (durationMs <= 0) return { view: to, done: true };
  // Clamp at 0: a rAF timestamp can precede the performance.now() taken at start.
  const p = Math.min(1, Math.max(0, elapsedMs / durationMs));
  if (p >= 1) return { view: { x: to.x, y: to.y, s: to.s }, done: true };
  const e = ease(p);
  return {
    view: { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, s: from.s + (to.s - from.s) * e },
    done: false,
  };
}

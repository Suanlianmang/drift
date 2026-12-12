// board/arrange.js — pure interactive layout for the variant board: push,
// resolve, lane bounds, tidy. No DOM, no clock, no I/O. Inputs are never
// mutated. Rect {x0, y0, x1, y1} in lane-relative world px.

import { FRAME_W } from "/ui/js/board/layout.js";

export const GAP = 110; // clearance between frames; tidy/placeAfter spacing
export const LANE_PAD = 60; // lane edge distance from its frames

function need(ok, msg) {
  if (!ok) throw new Error(msg);
}

export function worldDelta(dxPx, dyPx, scale) {
  need(Number.isFinite(scale) && scale > 0, `scale must be a positive number: ${scale}`);
  return { dx: dxPx / scale, dy: dyPx / scale };
}

export function overlaps(a, b, gap = 0) {
  return a.x0 < b.x1 + gap && b.x0 < a.x1 + gap && a.y0 < b.y1 + gap && b.y0 < a.y1 + gap;
}

export function anyOverlap(rects, gap = 0) {
  return rects.some((a, i) => rects.some((b, j) => j > i && overlaps(a, b, gap)));
}

const lo = (r, axis) => (axis === "x" ? r.x0 : r.y0);
const hi = (r, axis) => (axis === "x" ? r.x1 : r.y1);

function shifted(r, axis, to) {
  const d = to - lo(r, axis);
  return axis === "x" ? { ...r, x0: r.x0 + d, x1: r.x1 + d } : { ...r, y0: r.y0 + d, y1: r.y1 + d };
}

// Move frame `i` of `out` along `axis` in direction t until it clears every settled frame.
function clear(out, i, settled, axis, t, gap) {
  const near = (j) => overlaps(out[i], out[j], gap - 1e-6);
  let hit = settled.find(near);
  while (hit !== undefined) {
    const s = out[hit];
    out[i] = t > 0 ? shifted(out[i], axis, hi(s, axis) + gap) : shifted(out[i], axis, lo(s, axis) - gap - (hi(out[i], axis) - lo(out[i], axis)));
    hit = settled.find(near);
  }
}

export function push(rects, movedIdx, to, { gap = GAP } = {}) {
  need(Number.isInteger(movedIdx) && movedIdx >= 0 && movedIdx < rects.length, `movedIdx out of range: ${movedIdx}`);
  need(Number.isFinite(to.x) && Number.isFinite(to.y), "to must be finite");
  const old = rects[movedIdx];
  const dx = to.x - old.x0;
  const dy = to.y - old.y0;
  const axis = Math.abs(dx) >= Math.abs(dy) ? "x" : "y";
  const s = (axis === "x" ? dx : dy) < 0 ? -1 : 1;
  const out = rects.map((r) => ({ ...r }));
  out[movedIdx] = { x0: to.x, y0: to.y, x1: to.x + (old.x1 - old.x0), y1: to.y + (old.y1 - old.y0) };
  const a = out[movedIdx];
  const sweep = { x0: Math.min(old.x0, a.x0), y0: Math.min(old.y0, a.y0), x1: Math.max(old.x1, a.x1), y1: Math.max(old.y1, a.y1) };
  const mc = (lo(old, axis) + hi(old, axis)) / 2;
  const ahead = [];
  const behind = [];
  rects.forEach((r, i) => {
    if (i === movedIdx) return;
    const c = (lo(r, axis) + hi(r, axis)) / 2;
    (s > 0 ? c >= mc : c <= mc) ? ahead.push(i) : behind.push(i);
  });
  for (const [side, t] of [[ahead, s], [behind, -s]]) {
    // nearest to the moved frame first, along the direction they are shoved
    side.sort((a, b) => t * (t > 0 ? lo(rects[a], axis) : hi(rects[a], axis)) - t * (t > 0 ? lo(rects[b], axis) : hi(rects[b], axis)) || a - b);
    const settled = [movedIdx];
    for (const i of side) {
      // a frame the drag swept over stays ahead of the moved frame, even once it is fully passed
      if (t === s && overlaps(out[i], sweep, gap - 1e-6)) {
        out[i] = shifted(out[i], axis, t > 0 ? hi(a, axis) + gap : lo(a, axis) - gap - (hi(out[i], axis) - lo(out[i], axis)));
      }
      clear(out, i, settled, axis, t, gap);
      settled.push(i);
    }
  }
  return out;
}

// Height changes: frames in (y0, x0, index) order drop below anything too close.
export function resolve(rects, { gap = GAP } = {}) {
  const out = rects.map((r) => ({ ...r }));
  const order = rects.map((_, i) => i).sort((a, b) => rects[a].y0 - rects[b].y0 || rects[a].x0 - rects[b].x0 || a - b);
  const taken = [];
  for (const i of order) {
    const near = (j) => overlaps(out[i], out[j], gap - 1e-6);
    let hit = taken.find(near);
    while (hit !== undefined) {
      out[i] = shifted(out[i], "y", out[hit].y1 + gap);
      hit = taken.find(near);
    }
    taken.push(i);
  }
  return out;
}

export function laneBounds(rects, prev = null, { dragging = false, pad = LANE_PAD } = {}) {
  if (!rects.length) return null;
  const fit = {
    x0: Math.min(...rects.map((r) => r.x0)) - pad, y0: Math.min(...rects.map((r) => r.y0)) - pad,
    x1: Math.max(...rects.map((r) => r.x1)) + pad, y1: Math.max(...rects.map((r) => r.y1)) + pad,
  };
  if (!(dragging && prev)) return fit;
  return {
    x0: Math.min(prev.x0, fit.x0), y0: Math.min(prev.y0, fit.y0),
    x1: Math.max(prev.x1, fit.x1), y1: Math.max(prev.y1, fit.y1),
  };
}

export function orderByX(rects) {
  return rects.map((_, i) => i).sort((a, b) => rects[a].x0 - rects[b].x0 || rects[a].y0 - rects[b].y0 || a - b);
}

export function tidy(rects, order, { gap = GAP } = {}) {
  need(order.length === rects.length && new Set(order).size === rects.length
    && order.every((i) => Number.isInteger(i) && i >= 0 && i < rects.length), "order must be a permutation of 0..n-1");
  const out = new Array(rects.length);
  let x = 0;
  for (const i of order) {
    const r = rects[i];
    out[i] = { x0: x, y0: 0, x1: x + (r.x1 - r.x0), y1: r.y1 - r.y0 };
    x = out[i].x1 + gap;
  }
  return out;
}

export function placeAfter(rects, h, { w = FRAME_W, gap = GAP } = {}) {
  const x0 = rects.length ? Math.max(...rects.map((r) => r.x1)) + gap : 0;
  return { x0, y0: 0, x1: x0 + w, y1: h };
}

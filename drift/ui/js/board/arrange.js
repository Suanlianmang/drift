// board/arrange.js — pure interactive layout for the variant board: drag
// with push, resolve, lane bounds, tidy. No DOM, no clock, no I/O. Inputs are never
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

// ---- Drag with push -------------------------------------------------------
// Model: gridstack's float mode (engine _fixCollisions + _packNodes) with
// react-grid-layout's one-axis collision push (DragResolver.move/moveAway),
// generalised to a free 2D lane. Incremental: each pointer move steps the
// dragged frame in sub-steps of at most STEP px; at each step
//   1. push: a frame the mover touches is moved along ONE axis, just ahead of
//      the mover; pushed frames push in turn (chain). Nothing else moves.
//   2. return: every pushed frame slides back toward its drag-start spot as
//      far as free space allows, never past that spot (d-061).
// A frame's push direction (axis + sign) is frozen at first contact: the
// drag's heading then (dominant axis of its recent travel), or its pusher's
// direction in a chain; see metDir for frames met off the heading. It is
// forgotten once the frame is back at its start. "Touch" = within `gap` along
// the push axis and really overlapping across it, so a frame in the next row
// is pushed only when the dragged frame actually reaches into it. Frames
// behind a pusher are left alone. Every loop is bounded; if the chain push
// hits its bound, settle() resolves that step instead, so the drag never
// stalls and the layout never overlaps.

const STEP = 40; // max world px per sub-step: a frame can never be jumped over
const LEASH = 80; // heading = dominant axis of the last LEASH px of travel; < GAP, so a turn
// registers before the frame turned into is reached
const EPS = 1e-6;

const lo = (r, axis) => (axis === "x" ? r.x0 : r.y0);
const hi = (r, axis) => (axis === "x" ? r.x1 : r.y1);
const cross = (axis) => (axis === "x" ? "y" : "x");

function shifted(r, axis, to) {
  const d = to - lo(r, axis);
  return axis === "x" ? { ...r, x0: r.x0 + d, x1: r.x1 + d } : { ...r, y0: r.y0 + d, y1: r.y1 + d };
}

function moveTo(r, x, y) {
  return { x0: x, y0: y, x1: x + (r.x1 - r.x0), y1: y + (r.y1 - r.y0) };
}

// p touches q for a push along `axis`: within gap along it, really overlapping across it.
function touches(p, q, axis, gap) {
  const c = cross(axis);
  return lo(p, axis) < hi(q, axis) + gap - EPS && lo(q, axis) < hi(p, axis) + gap - EPS
    && lo(p, c) < hi(q, c) - EPS && lo(q, c) < hi(p, c) - EPS;
}

function dominant(dx, dy, prev) {
  if (dx === 0 && dy === 0) return prev;
  if (Math.abs(dx) >= Math.abs(dy)) return { axis: "x", s: dx < 0 ? -1 : 1 };
  return { axis: "y", s: dy < 0 ? -1 : 1 };
}

// Position of frame r placed just ahead of pusher p along dir.
function ahead(r, p, dir, gap) {
  if (dir.s > 0) return shifted(r, dir.axis, hi(p, dir.axis) + gap);
  return shifted(r, dir.axis, lo(p, dir.axis) - gap - (hi(r, dir.axis) - lo(r, dir.axis)));
}

// Frame j (rect r) is in front of pusher p (rect `from` before this push),
// seen along dir. Ties go by index, so two frames never push each other.
function inFront(from, r, dir, p, j) {
  const d = dir.s * (lo(r, dir.axis) - lo(from, dir.axis));
  if (Math.abs(d) > EPS) return d > 0;
  return j > p;
}

// Direction for a frame r the dragged frame m (at `from` before this step)
// meets for the first time: always the heading's axis. Toward the heading if
// r is in front of m; if r is behind (m's corner came at it sideways), only a
// real overlap pushes it, away from m. null: r is not touched.
function metDir(swept, from, m, r, heading, gap) {
  if (!touches(swept, r, heading.axis, gap)) return null;
  if (inFront(from, r, heading, 0, 0)) return heading;
  if (!overlaps(m, r)) return null;
  return { axis: heading.axis, s: -heading.s };
}

// Direction pusher p pushes frame j in, or null if p leaves j alone: a pushed
// frame keeps its direction; a frame met in a chain takes its pusher's; one
// behind its pusher is pushed only if really overlapped.
function pushDir(out, dirs, mi, p, j, from, heading, gap) {
  const swept = hull(from, out[p]);
  if (!dirs[j] && p === mi) return metDir(swept, from, out[mi], out[j], heading, gap);
  const dir = dirs[j] || dirs[p];
  if (!touches(swept, out[j], dir.axis, gap)) return null;
  if (inFront(from, out[j], dir, p, j) || overlaps(out[p], out[j])) return dir;
  return null;
}

function hull(a, b) {
  return { x0: Math.min(a.x0, b.x0), y0: Math.min(a.y0, b.y0), x1: Math.max(a.x1, b.x1), y1: Math.max(a.y1, b.y1) };
}

// Step 1: chain push from the dragged frame `mi`, which just moved from `prev`.
// A pusher touches with the whole area it swept this step, so no frame is
// jumped over. Returns false if the bound is hit.
function pushChain(out, dirs, mi, prev, heading, gap) {
  const n = out.length;
  const queue = [{ p: mi, from: prev }];
  for (let guard = 0; queue.length; guard++) {
    if (guard > n * n + n) return false;
    const { p, from } = queue.shift();
    for (let j = 0; j < n; j++) {
      if (j === mi || j === p) continue;
      const dir = pushDir(out, dirs, mi, p, j, from, heading, gap);
      if (!dir) continue;
      const was = out[j];
      out[j] = ahead(was, out[p], dir, gap);
      if (touches(out[mi], out[j], dir.axis, gap)) out[j] = ahead(out[j], out[mi], dir, gap);
      dirs[j] = dir;
      queue.push({ p: j, from: was });
    }
  }
  return true;
}

// Fallback when pushChain hits its bound (frames with mixed push directions
// shoving each other): frames are placed nearest-to-the-dragged-frame first,
// each moved along its direction past every placed frame it overlaps. A frame
// only moves forward and never meets a frame it has passed, so this ends after
// at most n moves per frame and leaves no overlap.
function settle(out, dirs, mi, heading, gap) {
  const c = (r) => (lo(r, heading.axis) + hi(r, heading.axis)) / 2;
  const order = out.map((_, j) => j).filter((j) => j !== mi)
    .sort((a, b) => Math.abs(c(out[a]) - c(out[mi])) - Math.abs(c(out[b]) - c(out[mi])) || a - b);
  const placed = [mi];
  for (const j of order) {
    const dir = dirs[j] || { axis: heading.axis, s: c(out[j]) < c(out[mi]) ? -1 : 1 };
    for (let t = 0; t <= placed.length; t++) {
      const hit = placed.find((k) => overlaps(out[j], out[k]));
      if (hit === undefined) break;
      out[j] = ahead(out[j], out[hit], dir, gap);
      dirs[j] = dir;
    }
    placed.push(j);
  }
}

// How far frame j may slide back toward its start along its push direction.
function returnSpot(out, base, dirs, j, gap) {
  const { axis, s } = dirs[j];
  const r = out[j];
  let to = lo(base[j], axis);
  for (let k = 0; k < out.length; k++) {
    if (k === j || !touches(r, out[k], axis, Infinity)) continue; // only frames across its path
    if (s > 0 && hi(out[k], axis) <= lo(r, axis) + EPS) to = Math.max(to, hi(out[k], axis) + gap);
    if (s < 0 && lo(out[k], axis) >= hi(r, axis) - EPS) to = Math.min(to, lo(out[k], axis) - gap - (hi(r, axis) - lo(r, axis)));
  }
  return s > 0 ? Math.min(to, lo(r, axis)) : Math.max(to, lo(r, axis));
}

// Step 2: pushed frames slide back toward their start, nearest-to-start first.
function returnPushed(out, base, dirs, gap) {
  const n = out.length;
  for (let pass = 0; pass <= n; pass++) {
    let moved = false;
    const order = out.map((_, j) => j).filter((j) => dirs[j])
      .sort((a, b) => dirs[a].s * lo(out[a], dirs[a].axis) - dirs[b].s * lo(out[b], dirs[b].axis));
    for (const j of order) {
      const to = returnSpot(out, base, dirs, j, gap);
      if (Math.abs(to - lo(out[j], dirs[j].axis)) > EPS) {
        out[j] = shifted(out[j], dirs[j].axis, to);
        moved = true;
      }
      if (Math.abs(lo(out[j], dirs[j].axis) - lo(base[j], dirs[j].axis)) <= EPS) {
        out[j] = { ...base[j] };
        dirs[j] = null;
      }
    }
    if (!moved) return;
  }
}

// Start a drag of frame `i`. The state is a plain value; dragTo returns a new one.
export function dragStart(rects, i) {
  need(Array.isArray(rects), "rects must be an array");
  need(Number.isInteger(i) && i >= 0 && i < rects.length, `drag index out of range: ${i}`);
  const base = rects.map((r) => ({ ...r }));
  return {
    i, base, rects: base.map((r) => ({ ...r })), dirs: base.map(() => null),
    at: { x: base[i].x0, y: base[i].y0 }, trail: { x: base[i].x0, y: base[i].y0 },
    heading: { axis: "x", s: 1 },
  };
}

// Move the dragged frame to drag-start + (dx, dy) world px; returns the next state.
export function dragTo(state, dx, dy, { gap = GAP } = {}) {
  need(Number.isFinite(dx) && Number.isFinite(dy), "drag delta must be finite");
  const { i, base } = state;
  const to = { x: base[i].x0 + dx, y: base[i].y0 + dy };
  let trail = state.trail;
  const v = { x: to.x - trail.x, y: to.y - trail.y };
  const len = Math.hypot(v.x, v.y);
  if (len > LEASH) trail = { x: to.x - (v.x * LEASH) / len, y: to.y - (v.y * LEASH) / len };
  const heading = dominant(to.x - trail.x, to.y - trail.y, state.heading);
  let out = state.rects.map((r) => ({ ...r }));
  let dirs = state.dirs.slice();
  const steps = Math.min(10000, Math.max(1, Math.ceil(Math.hypot(to.x - state.at.x, to.y - state.at.y) / STEP)));
  for (let k = 1; k <= steps; k++) {
    const nx = state.at.x + ((to.x - state.at.x) * k) / steps;
    const ny = state.at.y + ((to.y - state.at.y) * k) / steps;
    let next = out.map((r) => ({ ...r }));
    let nextDirs = dirs.slice();
    next[i] = moveTo(base[i], nx, ny);
    if (!pushChain(next, nextDirs, i, out[i], heading, gap)) {
      next = out.map((r) => ({ ...r }));
      nextDirs = dirs.slice();
      next[i] = moveTo(base[i], nx, ny);
      settle(next, nextDirs, i, heading, gap);
    }
    returnPushed(next, base, nextDirs, gap);
    out = next;
    dirs = nextDirs;
  }
  return { i, base, rects: out, dirs, at: { x: out[i].x0, y: out[i].y0 }, trail, heading };
}

// Height changes: frames in (y0, x0, index) order that overlap one placed
// before them drop below it with the gap. Frames that merely sit closer than
// the gap (a drop can leave them so) stay where they are.
export function resolve(rects, { gap = GAP } = {}) {
  const out = rects.map((r) => ({ ...r }));
  const order = rects.map((_, i) => i).sort((a, b) => rects[a].y0 - rects[b].y0 || rects[a].x0 - rects[b].x0 || a - b);
  const taken = [];
  for (const i of order) {
    const near = (j) => overlaps(out[i], out[j], -EPS);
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

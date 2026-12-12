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
// generalised to a free 2D lane, plus minimum-translation contact resolution.
// Incremental: each pointer move steps the dragged frame in sub-steps of at
// most STEP px; at each sub-step
//   1. push: a frame a pusher approaches is moved along ONE axis, away from
//      the pusher, by just what keeps their clearance; pushed frames push in
//      turn (chain). Nothing else moves.
//   2. return: every pushed frame slides back toward its drag-start spot as
//      far as free space allows, never past that spot (d-061), at most
//      (sub-step length + RET) px per sub-step.
// Contact (see `contact`): a pusher approaches frame r along an axis when they
// were apart along it before the sub-step, really overlap across it after, and
// their clearance along it dropped below what is kept: min(gap, clearance
// before) along the pusher's own motion axis (the drag heading, or a chain
// frame's push axis), TOUCH (1 px) along the other axis (so a frame the drag only slides
// past is never moved; only a real overlap pushes it). If both axes qualify
// (a corner), the one needing the smaller move wins. Each push therefore moves
// a frame no further than the pusher moved this sub-step (+ GROW for a frame
// already pushed, whose clearance widens back toward the gap): no teleport.
// A frame's push axis is frozen at first contact and forgotten once it is back
// at its start. Every loop is bounded; if the chain push hits its bound, or a
// frame frozen on one axis is overlapped along the other, settle() resolves
// that sub-step instead, so the drag never stalls and never overlaps.

const STEP = 40; // max world px per sub-step: a frame can never be jumped over
const LEASH = 80; // heading = dominant axis of the last LEASH px of travel; < GAP, so a turn
// registers before the frame turned into is reached
const GROW = 8; // a pushed frame's clearance to its pusher widens by at most this per sub-step
const RET = 40; // a returning frame moves at most (sub-step length + RET) per sub-step
const TOUCH = 1; // least clearance a push keeps: frames never share an edge (float-safe)
const EPS = 1e-6;

const lo = (r, axis) => (axis === "x" ? r.x0 : r.y0);
const hi = (r, axis) => (axis === "x" ? r.x1 : r.y1);
const cross = (axis) => (axis === "x" ? "y" : "x");
const size = (r, axis) => hi(r, axis) - lo(r, axis);

function shifted(r, axis, to) {
  const d = to - lo(r, axis);
  return axis === "x" ? { ...r, x0: r.x0 + d, x1: r.x1 + d } : { ...r, y0: r.y0 + d, y1: r.y1 + d };
}

function moveTo(r, x, y) {
  return { x0: x, y0: y, x1: x + (r.x1 - r.x0), y1: y + (r.y1 - r.y0) };
}

function dominant(dx, dy, prev) {
  if (dx === 0 && dy === 0) return prev;
  if (Math.abs(dx) >= Math.abs(dy)) return { axis: "x", s: dx < 0 ? -1 : 1 };
  return { axis: "y", s: dy < 0 ? -1 : 1 };
}

// Side of p that r is on along axis: +1 after it, -1 before it.
function sideOf(p, r, axis) {
  return lo(r, axis) - hi(p, axis) >= lo(p, axis) - hi(r, axis) ? 1 : -1;
}

// Clearance from p to r along axis, measured on side s (negative = overlap).
function sepOn(p, r, axis, s) {
  return s > 0 ? lo(r, axis) - hi(p, axis) : lo(p, axis) - hi(r, axis);
}

function overlapsAcross(p, r, axis) {
  const c = cross(axis);
  return lo(p, c) < hi(r, c) - EPS && lo(r, c) < hi(p, c) - EPS;
}

// Push of frame r along `axis` by a pusher that moved from `from` to `to`, or
// null if this is no contact on that axis. `kept` = clearance the pusher keeps
// on that axis; `by` = how far r must move (away from the pusher, side s).
function contactOn(from, to, r, axis, motion, pushed, gap) {
  const s = sideOf(from, r, axis);
  const before = sepOn(from, r, axis, s);
  if (before < -EPS) return null; // overlapping along it already: not an approach on this axis
  if (!overlapsAcross(to, r, axis)) return null;
  const now = sepOn(to, r, axis, s);
  if (now >= before - EPS) return null; // not approaching
  const kept = axis === motion || pushed ? Math.min(gap, Math.max(TOUCH, before + (pushed ? GROW : 0))) : TOUCH;
  if (now >= kept - EPS) return null;
  return { axis, s, by: kept - now };
}

// The push a pusher (moving along `motion`) gives frame r, whose frozen push
// axis is `frozen` (null if not pushed): the axis needing the smaller move;
// { clash: true } if r would be overlapped along the axis it may not move on.
function contact(from, to, r, motion, frozen, gap) {
  const hits = ["x", "y"].map((a) => contactOn(from, to, r, a, motion, frozen !== null, gap)).filter(Boolean);
  if (frozen === null) {
    hits.sort((a, b) => a.by - b.by || (a.axis === motion ? -1 : 1));
    return hits[0] || null;
  }
  const own = hits.find((h) => h.axis === frozen);
  if (own) return own;
  const other = hits.find((h) => h.axis !== frozen);
  if (other && sepOn(to, r, other.axis, other.s) < -EPS) return { clash: true };
  return null;
}

// Step 1: chain push from the dragged frame `mi`, which just moved from `prev`
// along heading `motion`. Returns false if the bound is hit or a frame clashes.
function pushChain(out, dirs, mi, prev, motion, gap) {
  const n = out.length;
  const queue = [{ p: mi, from: prev, motion }];
  for (let guard = 0; queue.length; guard++) {
    if (guard > n * n + n) return false;
    const q = queue.shift();
    for (let j = 0; j < n; j++) {
      if (j === mi || j === q.p) continue;
      const hit = contact(q.from, out[q.p], out[j], q.motion, dirs[j], gap);
      if (!hit) continue;
      if (hit.clash) return false;
      const was = out[j];
      out[j] = shifted(was, hit.axis, lo(was, hit.axis) + hit.s * hit.by);
      dirs[j] = hit.axis;
      queue.push({ p: j, from: was, motion: hit.axis });
    }
  }
  return true;
}

// Fallback for a sub-step pushChain cannot do: frames are placed
// nearest-to-the-dragged-frame first, each moved along its axis (frozen, else
// the heading's), one way only (away from the first frame it hits), past every
// placed frame it overlaps. Moving one way, a frame never meets a frame it has
// passed, so this ends after at most n moves per frame and leaves no overlap.
function settle(out, dirs, mi, motion, gap) {
  const c = (r, a) => (lo(r, a) + hi(r, a)) / 2;
  const order = out.map((_, j) => j).filter((j) => j !== mi)
    .sort((a, b) => Math.hypot(c(out[a], "x") - c(out[mi], "x"), c(out[a], "y") - c(out[mi], "y"))
      - Math.hypot(c(out[b], "x") - c(out[mi], "x"), c(out[b], "y") - c(out[mi], "y")) || a - b);
  const placed = [mi];
  for (const j of order) {
    const axis = dirs[j] || motion;
    let s = 0;
    for (let t = 0; t <= placed.length; t++) {
      const hit = placed.find((k) => overlaps(out[j], out[k]));
      if (hit === undefined) break;
      if (s === 0) s = c(out[j], axis) < c(out[hit], axis) ? -1 : 1;
      const to = s > 0 ? hi(out[hit], axis) + gap : lo(out[hit], axis) - gap - size(out[j], axis);
      out[j] = shifted(out[j], axis, s > 0 ? Math.max(to, lo(out[j], axis)) : Math.min(to, lo(out[j], axis)));
      dirs[j] = axis;
    }
    placed.push(j);
  }
}

// Clearance frame j keeps from frame k when sliding home: the gap, or less if
// they sat closer than that at drag start (so j can get back to its start).
function homeGap(base, j, k, axis, gap) {
  if (!overlapsAcross(base[j], base[k], axis)) return gap;
  const d = sepOn(base[k], base[j], axis, sideOf(base[k], base[j], axis));
  return Math.min(gap, Math.max(0, d));
}

// Where pushed frame j may slide to, toward its start along its axis: as far
// as frames across its path allow, never past its start.
function returnSpot(out, base, axis, j, gap) {
  const r = out[j];
  const cur = lo(r, axis);
  const home = lo(base[j], axis);
  let to = home;
  for (let k = 0; k < out.length; k++) {
    if (k === j || !overlapsAcross(r, out[k], axis)) continue; // only frames across its path
    const g = homeGap(base, j, k, axis, gap);
    if (home < cur && hi(out[k], axis) <= cur + EPS) to = Math.max(to, hi(out[k], axis) + g);
    if (home > cur && lo(out[k], axis) >= hi(r, axis) - EPS) to = Math.min(to, lo(out[k], axis) - g - size(r, axis));
  }
  return home < cur ? Math.min(to, cur) : Math.max(to, cur);
}

// Step 2: pushed frames slide back toward their start, at most `limit` px
// each, nearest-to-start first. Returns true if no frame was held by `limit`.
function returnPushed(out, base, dirs, gap, limit) {
  const n = out.length;
  const left = out.map(() => limit);
  let free = true;
  for (let pass = 0; pass <= n; pass++) {
    let moved = false;
    const order = out.map((_, j) => j).filter((j) => dirs[j])
      .sort((a, b) => Math.abs(lo(out[a], dirs[a]) - lo(base[a], dirs[a])) - Math.abs(lo(out[b], dirs[b]) - lo(base[b], dirs[b])) || a - b);
    for (const j of order) {
      const axis = dirs[j];
      const cur = lo(out[j], axis);
      const want = returnSpot(out, base, axis, j, gap);
      const to = cur + Math.max(-left[j], Math.min(left[j], want - cur));
      if (Math.abs(to - want) > EPS) free = false;
      if (Math.abs(to - cur) > EPS) {
        out[j] = shifted(out[j], axis, to);
        left[j] -= Math.abs(to - cur);
        moved = true;
      }
      if (Math.abs(lo(out[j], axis) - lo(base[j], axis)) <= EPS) {
        out[j] = { ...base[j] };
        dirs[j] = null;
      }
    }
    if (!moved) return free;
  }
  return free;
}

// Start a drag of frame `i`. The state is a plain value; dragTo returns a new one.
export function dragStart(rects, i) {
  need(Array.isArray(rects), "rects must be an array");
  need(Number.isInteger(i) && i >= 0 && i < rects.length, `drag index out of range: ${i}`);
  const base = rects.map((r) => ({ ...r }));
  return {
    i, base, rects: base.map((r) => ({ ...r })), dirs: base.map(() => null),
    at: { x: base[i].x0, y: base[i].y0 }, trail: { x: base[i].x0, y: base[i].y0 },
    heading: { axis: "x", s: 1 }, settled: true, forced: false,
  };
}

// Move the dragged frame to drag-start + (dx, dy) world px; returns the next
// state. state.settled is false while a released frame is still sliding home:
// call dragTo again with the same delta (e.g. once per animation frame) to go on.
// state.forced is true if settle() had to resolve a sub-step of this call (the
// one place a frame may move further than its pusher did).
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
  let settled = true;
  let forced = false;
  const travel = Math.hypot(to.x - state.at.x, to.y - state.at.y);
  const steps = Math.min(10000, Math.max(1, Math.ceil(travel / STEP)));
  for (let k = 1; k <= steps; k++) {
    const nx = state.at.x + ((to.x - state.at.x) * k) / steps;
    const ny = state.at.y + ((to.y - state.at.y) * k) / steps;
    let next = out.map((r) => ({ ...r }));
    let nextDirs = dirs.slice();
    next[i] = moveTo(base[i], nx, ny);
    if (!pushChain(next, nextDirs, i, out[i], heading.axis, gap)) {
      next = out.map((r) => ({ ...r }));
      nextDirs = dirs.slice();
      next[i] = moveTo(base[i], nx, ny);
      settle(next, nextDirs, i, heading.axis, gap);
      forced = true;
    }
    settled = returnPushed(next, base, nextDirs, gap, travel / steps + RET);
    out = next;
    dirs = nextDirs;
  }
  return { i, base, rects: out, dirs, at: { x: out[i].x0, y: out[i].y0 }, trail, heading, settled, forced };
}

// Carry a drag over to a new frame list (frames added, removed or resized
// mid-drag). rects: the new layout; from[k]: frame k's index in the old state,
// or -1 for a new frame (its start is where it is now); i: the dragged frame.
// A frame's start moves with it if the relayout moved it, so its offset from
// its start stays on one axis.
export function dragRekey(state, rects, from, i) {
  need(Array.isArray(rects) && Array.isArray(from) && from.length === rects.length, "from must map every rect");
  need(from.every((f) => Number.isInteger(f) && f >= -1 && f < state.base.length), "from holds old indexes or -1");
  need(Number.isInteger(i) && i >= 0 && i < rects.length && from[i] >= 0, `dragged frame must be kept: ${i}`);
  const base = rects.map((r, k) => {
    const f = from[k];
    if (f < 0) return { ...r };
    const was = state.rects[f];
    return moveTo(r, state.base[f].x0 + (r.x0 - was.x0), state.base[f].y0 + (r.y0 - was.y0));
  });
  const dirs = from.map((f) => (f < 0 ? null : state.dirs[f]));
  return { ...state, i, base, rects: rects.map((r) => ({ ...r })), dirs, at: { x: rects[i].x0, y: rects[i].y0 } };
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

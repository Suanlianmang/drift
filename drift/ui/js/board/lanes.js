// board/lanes.js — pure lane stacking and lane label text for the screens
// board. No DOM, no clock, no I/O; inputs are never mutated.

import { LANE_PAD } from "/ui/js/board/arrange.js";

export const LANE_GAP = 240; // world px between one lane's box bottom and the next lane's box top (mock B LGAP)

function need(ok, msg) {
  if (!ok) throw new Error(msg);
}

function checkBox(b, k) {
  if (b === null) return;
  need(typeof b === "object", `box ${k} must be an object or null`);
  need([b.x0, b.y0, b.x1, b.y1].every(Number.isFinite), `box ${k} must have finite numbers`);
  need(b.y1 >= b.y0, `box ${k} must have y1 >= y0`);
}

// A lane with nothing counts as a zero-height box at its own origin.
const yOf = (b) => (b === null ? { y0: 0, y1: 0 } : b);

// boxes[k]: lane k's bounds in lane-relative px, or null. Returns tops[k], the
// world y of lane k's lane-relative y = 0. The anchor lane keeps anchorTop
// (the dragged lane never moves on screen, d-078); lanes below stack down from
// it and lanes above stack up, each exactly `gap` from its neighbour, so a lane
// that grows down pushes the lanes below and one that grows up pushes those
// above (d-041).
export function stackLanes(boxes, { anchor = 0, anchorTop = 0, gap = LANE_GAP } = {}) {
  need(Array.isArray(boxes) && boxes.length > 0, "boxes must be a non-empty array");
  boxes.forEach(checkBox);
  need(Number.isInteger(anchor) && anchor >= 0 && anchor < boxes.length, `anchor out of range: ${anchor}`);
  need(Number.isFinite(anchorTop), `anchorTop must be finite: ${anchorTop}`);
  need(Number.isFinite(gap) && gap >= 0, `gap must be finite and >= 0: ${gap}`);
  const tops = new Array(boxes.length);
  tops[anchor] = anchorTop;
  for (let k = anchor + 1; k < boxes.length; k++) {
    tops[k] = tops[k - 1] + yOf(boxes[k - 1]).y1 + gap - yOf(boxes[k]).y0;
  }
  for (let k = anchor - 1; k >= 0; k--) {
    tops[k] = tops[k + 1] + yOf(boxes[k + 1]).y0 - gap - yOf(boxes[k]).y1;
  }
  return tops;
}

// The one left edge every lane band shares, so the bands and their labels line
// up in one column (mock B): the lane origin x = 0 less the pad, or further left
// if any lane's box reaches past it. boxes as for stackLanes; null boxes are skipped.
export function laneLeft(boxes, { pad = LANE_PAD } = {}) {
  need(Array.isArray(boxes) && boxes.length > 0, "boxes must be a non-empty array");
  boxes.forEach(checkBox);
  need(Number.isFinite(pad) && pad >= 0, `pad must be finite and >= 0: ${pad}`);
  const lefts = boxes.filter((b) => b !== null).map((b) => b.x0);
  return Math.min(-pad, ...lefts);
}

// [name, "W × H", "N variant(s)"]; singular only for exactly one.
export function laneLabel({ name, width, height, count }) {
  need(typeof name === "string" && name.length > 0, "name must be a non-empty string");
  need(Number.isInteger(width) && width > 0, `width must be a positive integer: ${width}`);
  need(Number.isInteger(height) && height > 0, `height must be a positive integer: ${height}`);
  need(Number.isInteger(count) && count >= 0, `count must be a non-negative integer: ${count}`);
  return [name, `${width} × ${height}`, `${count} ${count === 1 ? "variant" : "variants"}`];
}

// board/lanes.js — pure lane stacking and lane label text for the screens
// board. No DOM, no clock, no I/O; inputs are never mutated.

export const LANE_GAP = 240; // world px between one lane's frames' bottom and the next lane's frames' top (mock B LGAP)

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

// [name, "W × H", "N variant(s)"]; singular only for exactly one, "missing" for none (mock B .lab).
export function laneLabel({ name, width, height, count, na = false }) {
  need(typeof name === "string" && name.length > 0, "name must be a non-empty string");
  need(Number.isInteger(width) && width > 0, `width must be a positive integer: ${width}`);
  need(Number.isInteger(height) && height > 0, `height must be a positive integer: ${height}`);
  need(Number.isInteger(count) && count >= 0, `count must be a non-negative integer: ${count}`);
  need(typeof na === "boolean", `na must be a boolean: ${na}`);
  const state = count > 0 ? `${count} ${count === 1 ? "variant" : "variants"}` : na ? "N/A" : "missing";
  return [name, `${width} × ${height}`, state];
}

const DEFAULT_LABEL = /^v\d+$/i;

// Mock B's "V1 Plain": V<ordinal> then a name. ordinal is 1-based, the variant's place among its
// entity's variants in creation order, so it stays put when frames are dragged. The name is the
// label unless that is empty or the default "v<n>", then the file's stem.
export function variantCaption({ ordinal, label, file }) {
  need(Number.isInteger(ordinal) && ordinal >= 1, `ordinal must be a positive integer: ${ordinal}`);
  need(typeof file === "string" && file.length > 0, "file must be a non-empty string");
  const real = typeof label === "string" && label.trim() !== "" && !DEFAULT_LABEL.test(label.trim());
  const name = real ? label.trim() : file.replace(/\.[^./]+$/, "");
  return `V${ordinal} ${name}`;
}

// What an inspector row says about one lane (mock B "Selected per type"): N/A, the chosen
// variant's caption, "none selected" when the lane has variants but not the chosen one, else "missing".
export function laneChoice({ na, count, chosenCaption }) {
  need(Number.isInteger(count) && count >= 0, `count must be a non-negative integer: ${count}`);
  if (na) return "N/A";
  if (chosenCaption) return chosenCaption;
  return count > 0 ? "none selected" : "missing";
}

// board/layout.js — pure geometry for boards. No DOM, no clock.
// Rect {x0, y0, x1, y1} in world px.

export const FRAME_W = 1440;
export const START_H = 900;
export const MIN_H = 200;

function need(ok, msg) {
  if (!ok) throw new Error(msg);
}

// One row of frames left to right: x0 = i * (w + gap), top edge at 0.
export function rowLayout(heights, { w = FRAME_W, gap = 110 } = {}) {
  need(heights.every((v) => Number.isFinite(v) && v > 0), `heights must be positive numbers: ${heights}`);
  return heights.map((height, i) => {
    const x0 = i * (w + gap);
    return { x0, y0: 0, x1: x0 + w, y1: height };
  });
}

// n tiles row-major in `cols` columns.
export function gridLayout(n, { cols = 4, w = 320, h = 200, gapX = 80, gapY = 120 } = {}) {
  need(Number.isInteger(n) && n >= 0, `n must be a non-negative integer: ${n}`);
  return Array.from({ length: n }, (_, i) => {
    const x0 = (i % cols) * (w + gapX);
    const y0 = Math.floor(i / cols) * (h + gapY);
    return { x0, y0, x1: x0 + w, y1: y0 + h };
  });
}

// The slot (0..n-1) of the gridLayout(n, opts) cell nearest the world point (x, y): the nearest
// column and row (cells repeat every w + gapX / h + gapY), clamped, then clamped to the last tile.
export function gridSlotAt(x, y, n, { cols = 4, w = 320, h = 200, gapX = 80, gapY = 120 } = {}) {
  need(Number.isInteger(n) && n > 0, `n must be a positive integer: ${n}`);
  need(Number.isFinite(x) && Number.isFinite(y), `x and y must be finite: ${x}, ${y}`);
  const rows = Math.ceil(n / cols);
  const col = Math.min(cols - 1, Math.max(0, Math.floor((x - w / 2 + (w + gapX) / 2) / (w + gapX))));
  const row = Math.min(rows - 1, Math.max(0, Math.floor((y - h / 2 + (h + gapY) / 2) / (h + gapY))));
  return Math.min(n - 1, row * cols + col);
}

// SVG path d: a line from a's right edge to b's left edge (each inset by pad)
// at the height of the shorter frame's middle, ending in an arrow head at b.
export function connectorPath(a, b, pad = 24) {
  const y = Math.min(a.y1, b.y1) / 2;
  const x0 = a.x1 + pad;
  const x1 = b.x0 - pad;
  return `M ${x0} ${y} L ${x1} ${y} M ${x1 - 14} ${y - 8} L ${x1} ${y} L ${x1 - 14} ${y + 8}`;
}

// Tile columns: counts[c] tiles stacked in column c. Column c starts at
// x0 = c * (w + colGap); tile r sits at y0 = r * (h + rowGap).
export function columnsLayout(counts, { w = 240, h = 120, colGap = 40, rowGap = 70 } = {}) {
  need(counts.every((n) => Number.isInteger(n) && n >= 0), `counts must be non-negative integers: ${counts}`);
  return counts.map((n, c) => Array.from({ length: n }, (_, r) => {
    const x0 = c * (w + colGap);
    const y0 = r * (h + rowGap);
    return { x0, y0, x1: x0 + w, y1: y0 + h };
  }));
}

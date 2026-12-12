// board/layout.js — pure geometry for boards. No DOM, no clock.
// Rect {x0, y0, x1, y1} in world px.

export const FRAME_W = 1440;
export const START_H = 900;
export const MIN_H = 200;

function need(ok, msg) {
  if (!ok) throw new Error(msg);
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

// A flow graph's grid: {col, row} per step id. steps: [{id}] in flow order; edges: [{from, to}].
// Arrows that close a loop (found by a depth-first walk from the steps nothing points to, in flow
// order) are left out of the columns and returned in `back`. A step's column is one past its
// furthest forward predecessor. In a column, steps sit by the lowest row of their predecessors,
// then flow order, each below the previous: a branch stacks under the main line.
export function flowGrid(steps, edges) {
  need(Array.isArray(steps) && Array.isArray(edges), "steps and edges must be arrays");
  const ids = steps.map((s) => s.id);
  const known = new Set(ids);
  need(known.size === ids.length, "step ids must be unique");
  need(edges.every((e) => known.has(e.from) && known.has(e.to) && e.from !== e.to), "edges must join two different known steps");
  const order = new Map(ids.map((id, i) => [id, i]));
  const out = new Map(ids.map((id) => [id, []]));
  for (const e of edges) out.get(e.from).push(e.to);
  for (const list of out.values()) list.sort((a, b) => order.get(a) - order.get(b));
  const hasIn = new Set(edges.map((e) => e.to));

  const state = new Map(); // id -> "open" | "done"
  const back = new Set(); // "from>to"
  const topo = []; // reverse post-order
  function walk(start) {
    const stack = [[start, 0]];
    state.set(start, "open");
    while (stack.length) {
      const top = stack[stack.length - 1];
      const next = out.get(top[0])[top[1]++];
      if (next === undefined) {
        state.set(top[0], "done");
        topo.push(top[0]);
        stack.pop();
      } else if (state.get(next) === "open") back.add(`${top[0]}>${next}`);
      else if (!state.has(next)) {
        state.set(next, "open");
        stack.push([next, 0]);
      }
    }
  }
  for (const id of ids) if (!hasIn.has(id) && !state.has(id)) walk(id);
  for (const id of ids) if (!state.has(id)) walk(id);
  topo.reverse();

  const forward = edges.filter((e) => !back.has(`${e.from}>${e.to}`));
  const preds = new Map(ids.map((id) => [id, []]));
  for (const e of forward) preds.get(e.to).push(e.from);
  const col = new Map();
  for (const id of topo) col.set(id, Math.max(0, ...preds.get(id).map((p) => col.get(p) + 1)));

  const row = new Map();
  const cols = Math.max(0, ...col.values()) + 1;
  for (let c = 0; c < cols; c++) {
    const here = ids.filter((id) => col.get(id) === c);
    const want = (id) => Math.min(Infinity, ...preds.get(id).map((p) => row.get(p)));
    here.sort((a, b) => (want(a) - want(b)) || (order.get(a) - order.get(b)));
    let last = -1;
    for (const id of here) {
      const w = want(id);
      const r = Math.max(Number.isFinite(w) ? w : 0, last + 1);
      row.set(id, r);
      last = r;
    }
  }
  const cells = new Map(ids.map((id) => [id, { col: col.get(id), row: row.get(id) }]));
  return { cells, back: [...back].map((k) => k.split(">").map(Number)) };
}

// SVG path d for a flow arrow from rect a to rect b (world px), ending in an arrow head at b.
// Forward (b right of a): an S-curve from a's right edge to b's left edge at mid height.
// Back (b at or left of a): a loop under both frames down to `floor`, into b's bottom edge.
export function flowArrowPath(a, b, { pad = 24, head = 16, floor = null } = {}) {
  if (b.x0 > a.x1) {
    const ya = (a.y0 + a.y1) / 2;
    const yb = (b.y0 + b.y1) / 2;
    const x0 = a.x1 + pad;
    const x1 = b.x0 - pad;
    const mx = (x0 + x1) / 2;
    return {
      d: `M ${x0} ${ya} C ${mx} ${ya}, ${mx} ${yb}, ${x1} ${yb} M ${x1 - head} ${yb - head * 0.6} L ${x1} ${yb} L ${x1 - head} ${yb + head * 0.6}`,
      mid: { x: mx, y: (ya + yb) / 2 },
    };
  }
  const ax = (a.x0 + a.x1) / 2 + (a.x1 - a.x0) / 6;
  const bx = (b.x0 + b.x1) / 2 - (b.x1 - b.x0) / 6;
  const y0 = a.y1 + pad;
  const y1 = b.y1 + pad;
  const fy = floor ?? Math.max(a.y1, b.y1) + 160;
  return {
    d: `M ${ax} ${y0} C ${ax} ${fy}, ${bx} ${fy}, ${bx} ${y1} M ${bx - head * 0.6} ${y1 + head} L ${bx} ${y1} L ${bx + head * 0.6} ${y1 + head}`,
    mid: { x: (ax + bx) / 2, y: (y0 + y1) / 4 + fy / 2 },
  };
}

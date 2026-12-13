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
// furthest forward predecessor. In a column, steps sit by the lowest row of their predecessors (so
// arrows stay straight), then by reach (how many steps can be reached forward from them, most first),
// then flow order, each below the previous: the main line takes the top row, branches stack under it.
// Steps with no arrow at all sit in a row of their own below everything else, in flow order; `unlinked`
// is the set of their ids and `linkedCount` how many steps have an arrow.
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

  // Reach: distinct steps reachable forward from each step (graphs are tiny, so one walk per step).
  const forwardOut = new Map(ids.map((id) => [id, []]));
  for (const e of forward) forwardOut.get(e.from).push(e.to);
  const reach = new Map();
  for (const id of ids) {
    const seen = new Set();
    const pending = [...forwardOut.get(id)];
    while (pending.length) {
      const next = pending.pop();
      if (seen.has(next)) continue;
      seen.add(next);
      pending.push(...forwardOut.get(next));
    }
    reach.set(id, seen.size);
  }

  const linked = ids.filter((id) => hasIn.has(id) || out.get(id).length > 0);
  const row = new Map();
  const cols = Math.max(0, ...linked.map((id) => col.get(id))) + 1;
  const want = (id) => Math.min(Infinity, ...preds.get(id).map((p) => row.get(p)));
  const above = (a, b) => {
    const [wa, wb] = [want(a), want(b)];
    if (wa !== wb) return wa < wb ? -1 : 1;
    return (reach.get(b) - reach.get(a)) || (order.get(a) - order.get(b));
  };
  for (let c = 0; c < cols; c++) {
    const here = linked.filter((id) => col.get(id) === c);
    here.sort(above);
    let last = -1;
    for (const id of here) {
      const w = want(id);
      const r = Math.max(Number.isFinite(w) ? w : 0, last + 1);
      row.set(id, r);
      last = r;
    }
  }
  const alone = ids.filter((id) => !linked.includes(id));
  const aloneRow = linked.length ? Math.max(...linked.map((id) => row.get(id))) + 1 : 0;
  alone.forEach((id, i) => {
    col.set(id, i);
    row.set(id, aloneRow);
  });
  const cells = new Map(ids.map((id) => [id, { col: col.get(id), row: row.get(id) }]));
  return { cells, back: [...back].map((k) => k.split(">").map(Number)), unlinked: new Set(alone), linkedCount: linked.length };
}

// Orthogonal flow arrows with rounded corners, for one lane. rects: Map stepId -> rect (world px);
// edges: [{id, from, to, back}] where back marks an arrow that closes a loop (flowGrid's `back`).
// Every arrow leaves its from-step's right edge and enters its to-step's left edge, so a flow always
// reads left to right. Ports spread along those edges, one per arrow, ordered by where the other end
// sits, so arrows do not cross at the frame. A forward arrow turns in the gutter after its from-step
// (each arrow its own track there); when a frame stands in the way (a skip over a column) it drops into
// the row gap below and climbs in the gutter before its to-step. A back arrow runs under the whole lane
// (each on its own track below `floor`) and climbs in the gutter before its to-step.
// gap: the column gutter width. Returns Map edgeId -> {d, mid: {x, y}} (mid: where its label sits).
export function flowRoutes(rects, edges, { gap, floor, radius = gap * 0.08, inset = gap * 0.025 } = {}) {
  need(rects instanceof Map && Array.isArray(edges), "rects must be a Map and edges an array");
  need(Number.isFinite(gap) && gap > 0, `gap must be positive: ${gap}`);
  const cy = (r) => (r.y0 + r.y1) / 2;
  const live = edges.filter((e) => rects.has(e.from) && rects.has(e.to));

  // Ports: forward arrows spread round the middle of the edge, by the far end's height; back arrows
  // low on the edge (they come and go below the lane).
  const portY = new Map(); // `${edgeId}:out` | `${edgeId}:in` -> y
  const single = new Map(); // `${stepId}:out|in` -> the step's only forward arrow on that side
  function ports(side, own, other) {
    const by = new Map();
    for (const e of live) {
      const k = `${e[own]}:${e.back ? "b" : "f"}`;
      if (!by.has(k)) by.set(k, []);
      by.get(k).push(e);
    }
    for (const [k, list] of by) {
      const r = rects.get(Number(k.split(":")[0]));
      const back = k.endsWith(":b");
      // Level ends: out, the nearer target higher; in, the nearer source higher (a far one comes from below).
      const dir = side === "out" ? 1 : -1;
      list.sort((p, q) => (cy(rects.get(p[other])) - cy(rects.get(q[other]))) || dir * (rects.get(p[other]).x0 - rects.get(q[other]).x0));
      const n = list.length;
      const step = back ? 0.05 : Math.min(0.14, 0.5 / n);
      const at = back ? 0.8 : 0.5;
      list.forEach((e, i) => portY.set(`${e.id}:${side}`, r.y0 + (r.y1 - r.y0) * (at + (i - (n - 1) / 2) * step)));
      if (!back && n === 1) single.set(`${list[0][own]}:${side}`, list[0]);
    }
  }
  ports("out", "from", "to");
  ports("in", "to", "from");
  // Straighten: where one end is a step's only forward arrow on that side, it lines up with the other
  // end when the frame's middle part reaches that height, so a plain chain draws as straight lines.
  const clampMid = (y, r) => Math.min(r.y1 - (r.y1 - r.y0) * 0.25, Math.max(r.y0 + (r.y1 - r.y0) * 0.25, y));
  for (const e of live) {
    if (e.back) continue;
    const a = rects.get(e.from);
    const b = rects.get(e.to);
    const ya = portY.get(`${e.id}:out`);
    const yb = portY.get(`${e.id}:in`);
    if (single.get(`${e.to}:in`) === e && clampMid(ya, b) === ya) portY.set(`${e.id}:in`, ya);
    else if (single.get(`${e.from}:out`) === e && clampMid(yb, a) === yb) portY.set(`${e.id}:out`, yb);
    else if (single.get(`${e.to}:in`) === e) portY.set(`${e.id}:in`, clampMid(ya, b));
  }

  // Is the horizontal run at y between x0 and x1 clear of every frame but `skip`?
  const pad = gap * 0.06;
  const blocked = (y, x0, x1, skip) => [...rects].some(([id, r]) => !skip.includes(id)
    && r.x1 > Math.min(x0, x1) && r.x0 < Math.max(x0, x1) && y > r.y0 - pad && y < r.y1 + pad);

  // Tracks in each gutter: arrows that turn there, the longest climb nearest the frame it leaves.
  const plans = new Map();
  const turnAt = new Map(); // gutter key -> [edge]
  for (const e of live) {
    const a = rects.get(e.from);
    const b = rects.get(e.to);
    const ya = portY.get(`${e.id}:out`);
    const yb = portY.get(`${e.id}:in`);
    const plan = { e, a, b, ya, yb, detour: false };
    if (!e.back) plan.detour = blocked(yb, a.x1 + gap / 2, b.x0, [e.from, e.to]) || blocked(ya, a.x1, a.x1 + gap / 2, [e.from]);
    plans.set(e.id, plan);
    if (e.back || plan.detour || Math.abs(ya - yb) > 0.5) {
      const key = Math.round(a.x1);
      if (!turnAt.has(key)) turnAt.set(key, []);
      turnAt.get(key).push(plan);
    }
  }
  const trackX = new Map();
  for (const [key, list] of turnAt) {
    const reach = (p) => (p.e.back || p.detour ? Infinity : Math.abs(p.yb - p.ya));
    list.sort((p, q) => (reach(q) - reach(p)) || (p.ya - q.ya));
    const n = list.length;
    const step = Math.min(gap * 0.08, (gap * 0.5) / n);
    // The last column has no gutter after it: its tracks stay close, inside the lane's padding.
    const last = ![...rects.values()].some((r) => r.x0 > key);
    const centre = last ? gap * 0.15 + ((n - 1) / 2) * step : gap / 2;
    list.forEach((p, i) => trackX.set(p.e.id, key + centre + (i - (n - 1) / 2) * step));
  }

  // Back arrows: one track each under the lane; climbs before the to-step, one track each there too.
  const backs = live.filter((e) => e.back);
  const below = floor ?? Math.max(...[...rects.values()].map((r) => r.y1)) + gap * 0.3;
  const climbs = new Map(); // to-step's x0 -> count so far
  const out = new Map();
  for (const p of plans.values()) {
    const { e, a, b, ya, yb } = p;
    const x0 = a.x1 + inset;
    const x1 = b.x0 - inset;
    const tx = trackX.get(e.id) ?? a.x1 + gap / 2;
    let pts;
    let mid;
    if (e.back || p.detour) {
      const kx = Math.round(b.x0);
      const k = climbs.get(kx) || 0;
      climbs.set(kx, k + 1);
      const cx = b.x0 - gap * 0.2 - k * gap * 0.06;
      let yc;
      if (e.back) yc = below + backs.indexOf(e) * gap * 0.08;
      else {
        const lo = Math.min(a.x1, b.x0);
        const hi = Math.max(a.x1, b.x0);
        const inWay = [...rects.values()].filter((r) => r.x1 > lo && r.x0 < hi);
        yc = Math.max(...inWay.map((r) => r.y1), Math.max(a.y1, b.y1)) + gap * 0.25;
      }
      pts = [[x0, ya], [tx, ya], [tx, yc], [cx, yc], [cx, yb], [x1, yb]];
      // A back arrow's label sits by its from-step (long loops would stack labels mid-lane).
      mid = e.back ? { x: Math.max(cx, tx - gap * 0.35), y: yc } : { x: (tx + cx) / 2, y: yc };
    } else {
      pts = [[x0, ya], [tx, ya], [tx, yb], [x1, yb]];
      mid = { x: Math.abs(ya - yb) < 0.5 ? (x0 + x1) / 2 : (tx + x1) / 2, y: yb };
    }
    out.set(e.id, { d: roundedPath(pts, radius), mid });
  }
  return out;
}

// SVG path d through points [[x, y]...] joined by straight runs, each corner rounded by up to r.
export function roundedPath(points, r) {
  const pts = [];
  for (const p of points) {
    const last = pts[pts.length - 1];
    if (last && Math.abs(last[0] - p[0]) < 0.5 && Math.abs(last[1] - p[1]) < 0.5) continue;
    pts.push(p);
  }
  // Drop points in the middle of a straight run.
  for (let i = pts.length - 2; i > 0; i--) {
    const [p, c, n] = [pts[i - 1], pts[i], pts[i + 1]];
    if ((p[0] - c[0]) * (n[1] - c[1]) - (p[1] - c[1]) * (n[0] - c[0]) === 0) pts.splice(i, 1);
  }
  const f = (v) => Math.round(v * 10) / 10;
  let d = `M ${f(pts[0][0])} ${f(pts[0][1])}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const [p, c, n] = [pts[i - 1], pts[i], pts[i + 1]];
    const l1 = Math.hypot(c[0] - p[0], c[1] - p[1]);
    const l2 = Math.hypot(n[0] - c[0], n[1] - c[1]);
    const rr = Math.min(r, l1 / 2, l2 / 2);
    const s = [c[0] + ((p[0] - c[0]) / l1) * rr, c[1] + ((p[1] - c[1]) / l1) * rr];
    const t = [c[0] + ((n[0] - c[0]) / l2) * rr, c[1] + ((n[1] - c[1]) / l2) * rr];
    d += ` L ${f(s[0])} ${f(s[1])} Q ${f(c[0])} ${f(c[1])} ${f(t[0])} ${f(t[1])}`;
  }
  const z = pts[pts.length - 1];
  return `${d} L ${f(z[0])} ${f(z[1])}`;
}

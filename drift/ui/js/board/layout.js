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
// furthest forward predecessor. Rows are a tree, like `tree` output: a chain continues along its row;
// any further arrow out of a step starts a new row below all rows so far, so each branch's subtree is its
// own block of rows under the sibling before it (siblings ordered by reach, how many steps can be
// reached forward from them, most first, then flow order). Roots stack the same way.
// Steps with no arrow at all keep flow order, get col = their flow index and sit on one row below every
// linked row; `unlinked` is the set of their ids and `linkedCount` how many steps have an arrow.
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
  // Rows, depth-first over the forward arrows (an explicit stack, no recursion). A step's first child
  // continues its row; every further child starts a new row below everything placed so far, so each
  // branch's whole subtree is a block of rows right under the sibling before it. A step reached by a
  // second path keeps its first placement. Along a row the columns only grow (a child's column is past
  // its parent's), so no two steps share a cell.
  const row = new Map();
  let used = -1;
  const place = (start, startRow) => {
    row.set(start, startRow);
    used = Math.max(used, startRow);
    const stack = [{ kids: childrenOf(start), next: 0, rowOwn: startRow, first: true }];
    while (stack.length) {
      const top = stack[stack.length - 1];
      while (top.next < top.kids.length && row.has(top.kids[top.next])) top.next++;
      if (top.next === top.kids.length) {
        stack.pop();
        continue;
      }
      const kid = top.kids[top.next++];
      row.set(kid, top.first ? top.rowOwn : used + 1);
      top.first = false;
      used = Math.max(used, row.get(kid));
      stack.push({ kids: childrenOf(kid), next: 0, rowOwn: row.get(kid), first: true });
    }
  };
  function childrenOf(id) {
    const kids = forwardOut.get(id).slice();
    kids.sort((a, b) => (reach.get(b) - reach.get(a)) || (order.get(a) - order.get(b)));
    return kids;
  }
  const roots = linked.filter((id) => preds.get(id).length === 0);
  for (const id of roots) if (!row.has(id)) place(id, used + 1);
  for (const id of linked) if (!row.has(id)) place(id, used + 1);
  // Steps with no arrow: one row below every linked row, col = their flow index among them.
  const alone = ids.filter((id) => !linked.includes(id));
  alone.forEach((id, i) => {
    col.set(id, i);
    row.set(id, used + 1);
  });
  const cells = new Map(ids.map((id) => [id, { col: col.get(id), row: row.get(id) }]));
  return { cells, back: [...back].map((k) => k.split(">").map(Number)), unlinked: new Set(alone), linkedCount: linked.length };
}

// Where every step of a flow sits, lane by lane, each lane laid out from its own arrows and spaced by its
// own frame size. lanes: [{id, width, height, grid (flowGrid of that lane's steps and arrows), edges:
// [{from, to, labelPx}], captionPx}] where labelPx is the arrow label's width in screen px (0 for none)
// and captionPx: Map stepId -> the caption's content width in screen px. s: the fit scale; text is
// screen-sized, so room for text is measured in screen px and turned to world px by u = 1 / s.
// Columns hold only the linked steps and are as wide as that lane needs (arrow, label, caption); the
// steps with no arrow sit on their own row below the linked rows and their back-arrow tracks, laid out
// left to right from x = 0. Each band spans only its own lane's content; lanes stack top-down, laneGap apart.
// Returns [{id, top, rects: Map stepId -> rect, room: Map stepId -> world px (the caption's room past
// the frame), band, floor, unit}] (unit: the lane's gutter size, the `gap` of flowRoutes).
export function flowPlace(lanes, { s, laneGap }) {
  need(Array.isArray(lanes), "lanes must be an array");
  need(Number.isFinite(s) && s > 0, `s must be positive: ${s}`);
  need(Number.isFinite(laneGap) && laneGap >= 0, `laneGap must be non-negative: ${laneGap}`);
  const u = 1 / Math.max(s, 0.04);

  const placed = lanes.map((lane) => {
    need(Number.isFinite(lane.width) && lane.width > 0 && Number.isFinite(lane.height) && lane.height > 0, "lane size must be positive");
    need(lane.captionPx instanceof Map && Array.isArray(lane.edges), "lane needs captionPx (Map) and edges (array)");
    need(lane.grid && lane.grid.cells instanceof Map && lane.grid.unlinked instanceof Set, "lane.grid must come from flowGrid");
    need(lane.grid.cells.size > 0, "lane.grid must have steps");
    return placeLane(lane);
  });

  // The lanes stack down (each lane's own padY above its first row); each band is as wide as its content.
  const out = [];
  let top = 0;
  placed.forEach((p, i) => {
    const rects = new Map();
    for (const [id, r] of p.rects) rects.set(id, { x0: r.x0, y0: r.y0 + top, x1: r.x1, y1: r.y1 + top });
    const band = { x0: -p.padX, y0: top - p.padY, x1: p.right + p.padX, y1: top + p.bottom };
    out.push({ id: lanes[i].id, top, rects, room: p.room, band, floor: top + p.floor, unit: p.base });
    if (i + 1 < placed.length) top = band.y1 + laneGap + placed[i + 1].padY;
  });
  return out;

  // One lane laid out from y = 0 (the caller shifts it down).
  function placeLane(lane) {
    const { width: w, height: h, grid } = lane;
    const allAlone = grid.linkedCount === 0;
    const ids = [...grid.cells.keys()];
    const linkedIds = allAlone ? [] : ids.filter((id) => !grid.unlinked.has(id));
    const aloneIds = ids.filter((id) => allAlone || grid.unlinked.has(id)).sort((a, b) => grid.cells.get(a).col - grid.cells.get(b).col);
    const columns = linkedIds.length ? Math.max(...linkedIds.map((id) => grid.cells.get(id).col)) + 1 : 0;
    const backKeys = new Set(grid.back.map(([a, b]) => `${a}>${b}`));
    const base = Math.max(36 * u, 0.12 * w);
    const capGap = (id) => Math.max(0, ((lane.captionPx.get(id) ?? 0) + 40) * u - w);
    const rowGap = Math.max(0.12 * h, 48 * u); // the next row's caption (~32 screen px) and a little air
    const gutter = new Array(columns).fill(base);
    for (const id of linkedIds) {
      const c = grid.cells.get(id).col;
      gutter[c] = Math.max(gutter[c], capGap(id));
    }
    for (const e of lane.edges) {
      if (backKeys.has(`${e.from}>${e.to}`) || !grid.cells.has(e.from) || grid.unlinked.has(e.from)) continue;
      const c = grid.cells.get(e.from).col;
      gutter[c] = Math.max(gutter[c], (e.labelPx + 32) * u);
    }
    const xs = [0];
    for (let c = 0; c < columns; c++) xs.push(xs[c] + w + gutter[c]);
    const rects = new Map();
    const put = (id, x0, row) => {
      const y0 = row * (h + rowGap);
      rects.set(id, { x0, y0, x1: x0 + w, y1: y0 + h });
    };
    for (const id of linkedIds) {
      const { col, row } = grid.cells.get(id);
      put(id, xs[col], row);
    }
    // Back arrows run on tracks just under the linked rows (floor); the steps with no arrow get their own
    // row below those tracks, from x = 0, no column shared with the linked steps.
    const backs = lane.edges.filter((e) => backKeys.has(`${e.from}>${e.to}`)).length;
    const linkedMaxY = Math.max(0, ...[...rects.values()].map((r) => r.y1));
    const floor = linkedMaxY + Math.max(base * 0.3, 24 * u);
    const tracksEnd = backs ? floor + (backs - 1) * base * 0.08 + 14 * u : linkedMaxY;
    const aloneTop = allAlone ? 0 : tracksEnd + Math.max(0.2 * h, 56 * u);
    let at = 0;
    aloneIds.forEach((id, i) => {
      if (i > 0) at += w + Math.max(base, capGap(aloneIds[i - 1]));
      rects.set(id, { x0: at, y0: aloneTop, x1: at + w, y1: aloneTop + h });
    });
    // Caption room: up to the next frame on the row; the last one has its own.
    const room = new Map();
    for (const [id, r] of rects) {
      const next = [...rects.values()].filter((o) => o.y0 === r.y0 && o.x0 >= r.x1 - 0.5).map((o) => o.x0);
      room.set(id, next.length ? Math.min(...next) - r.x1 : Math.max(base, capGap(id)));
    }
    const maxY = Math.max(tracksEnd, ...[...rects.values()].map((r) => r.y1));
    const padY = Math.max(base * 0.4, 40 * u);
    const bottom = maxY + padY;
    const right = Math.max(...[...rects].map(([id, r]) => r.x1 + room.get(id)));
    return { base, rects, room, floor, padY, padX: Math.max(base * 0.4, 24 * u), bottom, right };
  }
}

// Orthogonal flow arrows with rounded corners, for one lane. rects: Map stepId -> rect (world px);
// edges: [{id, from, to, back}] where back marks an arrow that closes a loop (flowGrid's `back`).
// A forward arrow leaves its from-step's right edge and enters its to-step's left edge, so a flow reads
// left to right. Ports spread along those edges, one per arrow, ordered by where the other end sits, so
// arrows do not cross at the frame. A forward arrow turns in the gutter after its from-step (each arrow
// its own track there); when a frame stands in the way (a skip over a column) it drops into the row gap
// below and climbs in the gutter before its to-step. A back arrow whose to-step lies wholly left of its
// from-step goes the short way: out of the from-step's left edge, along one gutter (the one right after
// the to-step, else the one right before the from-step; the first whose three runs are clear of other
// frames), into the to-step's right edge, so its head points left and reads as "back". Back arrows
// sharing a gutter get their own tracks, off the centre where the forward arrows turn. When neither
// gutter is clear, or the to-step is not wholly left (same column), it runs under the whole lane (each on
// its own track below `floor`) from the right edge and climbs in the gutter before its to-step. Gutters
// are measured from the rects (columns need not be equally spaced); `gap` is only the size unit: corner
// radius, inset, track spacing, padding.
// bundle: arrows that share an end share its runs, so they draw as one line until they part: one port
// per step and side, one turning track per from-step, one climb and one under-lane track per to-step.
// gap: the lane's unit gutter width (flowPlace's `unit`). Returns Map edgeId -> {d, mid: {x, y}} (mid: where its label sits).
export function flowRoutes(rects, edges, { gap, floor, radius = gap * 0.08, inset = gap * 0.025, bundle = false } = {}) {
  need(rects instanceof Map && Array.isArray(edges), "rects must be a Map and edges an array");
  need(Number.isFinite(gap) && gap > 0, `gap must be positive: ${gap}`);
  const cy = (r) => (r.y0 + r.y1) / 2;
  const live = edges.filter((e) => rects.has(e.from) && rects.has(e.to));

  // Ports: forward arrows spread round the middle of the edge, by the far end's height; back arrows
  // low on the edge (their own group, on the from-step's left / to-step's right edge, or the same
  // edges as forward ones on the under-the-lane fallback).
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
      const step = bundle ? 0 : back ? 0.05 : Math.min(0.14, 0.5 / n);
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

  // The gutter after a frame: the room to the nearest frame at or past its right edge (null: none, so
  // it is the last column). The gutter before a frame: the room back to the nearest frame ending at or
  // before its left edge (gap when none).
  const gutterAfter = (r) => {
    const next = [...rects.values()].filter((o) => o.x0 >= r.x1 - 0.5).map((o) => o.x0);
    return next.length ? Math.min(...next) - r.x1 : null;
  };
  const gutterBefore = (r) => {
    const prev = [...rects.values()].filter((o) => o.x1 <= r.x0 + 0.5).map((o) => o.x1);
    return prev.length ? r.x0 - Math.max(...prev) : gap;
  };

  // Is the horizontal run at y between x0 and x1 clear of every frame but `skip`?
  const pad = gap * 0.06;
  const blocked = (y, x0, x1, skip) => [...rects].some(([id, r]) => !skip.includes(id)
    && r.x1 > Math.min(x0, x1) && r.x0 < Math.max(x0, x1) && y > r.y0 - pad && y < r.y1 + pad);

  // Is the vertical run at x between y0 and y1 clear of every frame but `skip`?
  const blockedVertical = (x, y0, y1, skip) => [...rects].some(([id, r]) => !skip.includes(id)
    && r.y1 > Math.min(y0, y1) && r.y0 < Math.max(y0, y1) && x > r.x0 - pad && x < r.x1 + pad);

  // The gutter track x of a back arrow that goes the short way (b wholly left of a), or null: the
  // first of the two candidate gutters whose runs are clear. The track sits left of the gutter centre
  // (the to-step's side), by a share of the gutter's width, and arrows in one gutter step further left.
  // A back arrow's ports are low on both frames and a forward arrow's are mid-height, so a track left of
  // the centre, where the forward arrows turn, crosses neither their vertical nor their horizontals.
  const shortUsed = new Map(); // gutter centre -> back arrows so far
  function backGutterX(e, a, b, ya, yb) {
    if (b.x1 > a.x0 + 0.5) return null;
    const after = gutterAfter(b);
    const before = gutterBefore(a);
    const candidates = [{ centre: b.x1 + after / 2, width: after }, { centre: a.x0 - before / 2, width: before }];
    for (const { centre, width } of candidates) {
      const key = Math.round(centre);
      const gx = centre - Math.max(gap * 0.12, width * 0.3) - (shortUsed.get(key) || 0) * gap * 0.06;
      const skip = [e.from, e.to];
      if (blocked(ya, gx, a.x0, skip) || blocked(yb, b.x1, gx, skip) || blockedVertical(gx, ya, yb, skip)) continue;
      shortUsed.set(key, (shortUsed.get(key) || 0) + 1);
      return gx;
    }
    return null;
  }

  // Tracks in each gutter: arrows that turn there, the longest climb nearest the frame it leaves.
  const plans = new Map();
  const turnAt = new Map(); // gutter key -> [edge]
  for (const e of live) {
    const a = rects.get(e.from);
    const b = rects.get(e.to);
    const ya = portY.get(`${e.id}:out`);
    const yb = portY.get(`${e.id}:in`);
    const plan = { e, a, b, ya, yb, detour: false, backX: e.back ? backGutterX(e, a, b, ya, yb) : null };
    if (!e.back) plan.detour = blocked(yb, a.x1 + (gutterAfter(a) ?? gap) / 2, b.x0, [e.from, e.to]) || blocked(ya, a.x1, a.x1 + (gutterAfter(a) ?? gap) / 2, [e.from]);
    plans.set(e.id, plan);
    // A short back arrow has its own gutter track and turns nothing at the from-step's right edge.
    if (plan.backX === null && (e.back || plan.detour || Math.abs(ya - yb) > 0.5)) {
      const key = Math.round(a.x1);
      if (!turnAt.has(key)) turnAt.set(key, []);
      turnAt.get(key).push(plan);
    }
  }
  const trackX = new Map();
  for (const [key, list] of turnAt) {
    const reach = (p) => (p.e.back || p.detour ? Infinity : Math.abs(p.yb - p.ya));
    list.sort((p, q) => (reach(q) - reach(p)) || (p.ya - q.ya));
    // Bundled, a track is a from-step's: all its arrows turn on it.
    const trackOf = bundle ? (p) => p.e.from : (p) => p.e.id;
    const tracks = [...new Set(list.map(trackOf))];
    const n = tracks.length;
    const g = gutterAfter(list[0].a);
    const step = Math.min(gap * 0.08, ((g ?? gap) * 0.5) / n);
    // The last column has no gutter after it: its tracks stay close, inside the lane's padding.
    const centre = g === null ? gap * 0.15 + ((n - 1) / 2) * step : g / 2;
    list.forEach((p) => trackX.set(p.e.id, key + centre + (tracks.indexOf(trackOf(p)) - (n - 1) / 2) * step));
  }

  // Back arrows: one track each under the lane; climbs before the to-step, one track each there too.
  const backs = live.filter((e) => e.back);
  const below = floor ?? Math.max(...[...rects.values()].map((r) => r.y1)) + gap * 0.3;
  const climbs = new Map(); // to-step's x0 -> count so far
  const climbOf = new Map(); // bundled: to-step -> its one climb index
  const backTargets = [...new Set(backs.map((e) => e.to))];
  const out = new Map();
  for (const p of plans.values()) {
    const { e, a, b, ya, yb } = p;
    const x0 = a.x1 + inset;
    const x1 = b.x0 - inset;
    const tx = trackX.get(e.id) ?? a.x1 + (gutterAfter(a) ?? gap) / 2;
    let pts;
    let mid;
    if (p.backX !== null) {
      const gx = p.backX;
      const xa = a.x0 - inset;
      const xb = b.x1 + inset;
      pts = [[xa, ya], [gx, ya], [gx, yb], [xb, yb]];
      if (Math.abs(ya - yb) > gap * 0.3) mid = { x: gx, y: (ya + yb) / 2 };
      else if (xa - gx >= gx - xb) mid = { x: (xa + gx) / 2, y: ya };
      else mid = { x: (gx + xb) / 2, y: yb };
    } else if (e.back || p.detour) {
      const kx = Math.round(b.x0);
      let k = bundle ? climbOf.get(e.to) : undefined;
      if (k === undefined) {
        k = climbs.get(kx) || 0;
        climbs.set(kx, k + 1);
        if (bundle) climbOf.set(e.to, k);
      }
      const cx = b.x0 - gutterBefore(b) * 0.2 - k * gap * 0.06;
      let yc;
      if (e.back) yc = below + (bundle ? backTargets.indexOf(e.to) : backs.indexOf(e)) * gap * 0.08;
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

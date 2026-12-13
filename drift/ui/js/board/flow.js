// board/flow.js — a flow's board: the flow's steps drawn once per screen type, one lane each
// (smallest type first, as the screens board). A step is a screen at that type's size; a screen
// placed twice is two steps, the later one marked "again". The arrows are the real links: every
// /screen/<id> link in a step's file for that type (the server reads them) is an arrow to that screen's
// step, labelled with the link text. A link to a screen outside the flow hangs under its step as a
// chip ("off flow"; the sheet can add it as a step). Play (P) opens the flow in a new tab (ui/play.html).

import { h } from "/ui/js/dom.js";
import { statusMark } from "/ui/js/board/tiles.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, deltaLog, entityHead, sheetSection } from "/ui/js/board/inspector-parts.js";
import { flowGrid, flowRoutes } from "/ui/js/board/layout.js";
import { LANE_GAP } from "/ui/js/board/lanes.js";
import { openMenu } from "/ui/js/board/menu.js";
import { dotsIcon, externalIcon } from "/ui/js/icons.js";

const SVG_NS = "http://www.w3.org/2000/svg";
// Spacing in world px, all from the column gutter (half the widest type, at least 360), so a flow
// keeps its proportions whatever its screen types.
const colGap = (w) => Math.max(360, Math.round(w * 0.5));

const HELP = [
  ["/", "Find"],
  ["S", "Switch board"],
  ["[ ]", "Previous / next board"],
  ["⌫", "Back to the list"],
  ["P", "Play the flow (new tab)"],
  ["F", "Fit all steps"],
  ["1", "Actual size (selected step, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide board details"],
  ["↵", "Open selected screen in new tab"],
  ["Esc", "Leave focus, close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Select a step"],
  ["Dbl-click, double-tap", "Focus a step"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

export function createFlowBoard(container, { entity, deltas, api, keymap, navigate, rerender, win = window }) {
  let current = entity;
  let log = deltas;
  let screens = []; // every screen, for the add-step menu
  let lanes = []; // [{lane, top, rects: Map stepId -> rect, band, floor}]
  let gap = 360; // the column gutter (world px), set by layout()
  let unlinked = new Set(); // step ids with no arrow in any lane (while others have)
  let backSet = new Set(); // "from>to" for arrows that close a loop (in any lane)
  const bands = []; // lane band elements (with labels)
  let labelSlots = []; // [{el, lane, spots: [{x, y}]}]: each arrow label and where it may sit
  let overlaySvg = null; // the arrows' svg; null until the first layout
  let hovered = null; // {step} | {edge: id} | null: what the pointer is on
  const frames = new Map(); // item id "type:step" -> frame
  const frameKey = new Map(); // item id -> "file|na" it was built for
  const stepOf = (itemId) => Number(itemId.split(":")[1]);
  const typeOf = (itemId) => Number(itemId.split(":")[0]);

  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "No steps in this flow"),
    h("p", {}, "Add the first screen with + Step, or from the terminal."),
    h("code", { "data-canvas-ignore": "" }, `drift flows add-step --id ${entity.id} --screen N`),
  ]);

  async function run(verb, fn) {
    try {
      await fn();
    } catch (err) {
      win.alert(`Failed to ${verb}: ${err.message}`);
      await rerender();
    }
  }

  // After a write the response is the new flow; the SSE reload would bring it too, a moment later.
  async function write(verb, fn) {
    await run(verb, async () => apply(await fn()));
  }

  function onMore(anchor) {
    openMenu({ anchor, keymap, win, items: entityActions("flow", current, { api, win, navigate, onBoard: true }) });
  }

  // ---- data helpers -----------------------------------------------------------------
  const steps = () => current.steps || [];
  const edges = () => current.edges || [];
  const offFlowOf = (stepId, typeId) => (current.off_flow || []).filter((x) => x.step_id === stepId && x.type_id === typeId);
  const stepById = (id) => steps().find((s) => s.id === id);
  const stepNo = (id) => steps().findIndex((s) => s.id === id) + 1;
  const laneOf = (typeId) => (current.lanes || []).find((l) => l.type_id === typeId);
  const again = (step) => steps().some((s) => s.screen_id === step.screen_id && s.position < step.position);

  function play(stepId = null, typeId = null) {
    if (!steps().length) return;
    const sel = canvas.selectedId();
    const type = laneOf(typeId ?? (sel ? typeOf(sel) : (current.lanes || [])[current.lanes.length - 1]?.type_id));
    const q = new URLSearchParams({ flow: current.id });
    if (type) q.set("type", type.name);
    const start = stepId ?? (sel ? stepOf(sel) : null);
    if (start) q.set("step", start);
    win.open(`/ui/play.html?${q}`, "_blank", "noopener");
  }

  async function addStepMenu(anchor) {
    if (!screens.length) screens = await api.listScreens();
    const sel = canvas.selectedId();
    const after = sel ? stepOf(sel) : null;
    const head = after ? `After ${stepById(after)?.name}` : "At the end";
    openMenu({
      anchor, keymap, win,
      items: [{ group: head }, ...screens.map((s) => ({
        label: s.name, key: `add:${s.id}`,
        action: () => write("add step", () => api.addFlowStep(current.id, { screen_id: s.id, after })),
      }))],
    });
  }

  // ---- sheets -----------------------------------------------------------------------
  // The sheet's ⋯ button: destructive actions live only here.
  function moreBtn(items) {
    const more = h("button", {
      type: "button", class: "sheet-btn", "data-tip": "More actions", "aria-label": "More actions",
      onclick: () => openMenu({ anchor: more, keymap, win, items: items() }),
    }, dotsIcon());
    return more;
  }

  function stepMore(step, n) {
    return moreBtn(() => [
      { label: "Move earlier", key: "earlier", disabled: n <= 1, action: () => write("move step", () => api.moveFlowStep(current.id, step.id, n - 2)) },
      { label: "Move later", key: "later", disabled: n >= steps().length, action: () => write("move step", () => api.moveFlowStep(current.id, step.id, n)) },
      "sep",
      { label: "Remove step", key: "remove", danger: true, action: () => write("remove step", () => api.removeFlowStep(current.id, step.id)) },
    ]);
  }

  function stepSheet(itemId) {
    const step = stepById(stepOf(itemId));
    const typeId = typeOf(itemId);
    const lane = laneOf(typeId);
    const outs = edges().filter((e) => e.from_step === step.id && e.type_id === typeId);
    const arrowRows = outs.map((e) => h("div", { class: "sheet-row is-static" }, [
      h("span", {}, `→ ${stepById(e.to_step).name}${e.label ? ` “${e.label}”` : ""}`),
    ]));
    const offFlow = offFlowOf(step.id, typeId);
    const offRows = offFlow.map((x) => h("div", { class: "sheet-row is-static" }, [
      h("span", {}, `→ ${x.name || `screen #${x.screen_id} (missing)`}`),
      x.name ? h("button", { class: "btn", onclick: () => write("add step", () => api.addFlowStep(current.id, { screen_id: x.screen_id, after: step.id })) }, "Add as step") : null,
    ]));
    const file = step.files[String(typeId)];
    const n = stepNo(step.id);
    return {
      title: step.name,
      subtitle: `Step ${n} of ${steps().length} · ${lane?.name || ""}`,
      chips: [statusMark(step.status)],
      tools: [
        file ? h("button", { type: "button", class: "sheet-btn", "data-tip": "Open in new tab", "data-key": "↵", "aria-label": "Open in new tab", onclick: () => win.open(`/design/${file}`, "_blank", "noopener") }, externalIcon()) : null,
        stepMore(step, n),
      ].filter(Boolean),
      sections: [
        sheetSection(`Arrows out · ${outs.length}`, ...(outs.length ? arrowRows : [h("div", { class: "card-meta" }, "None. Arrows are the /screen/<id> links in this step's file.")])),
        offFlow.length ? sheetSection("Links off the flow", ...offRows) : null,
        sheetSection("Step", h("div", { class: "card-actions" }, [
          h("button", { class: "btn", onclick: () => play(step.id, typeId) }, "Play from here"),
        ])),
      ],
    };
  }

  function boardSheet() {
    // A row selects that step in the last lane (the widest type) and shows its sheet.
    const lastLane = (current.lanes || [])[(current.lanes || []).length - 1];
    const list = steps().map((s, i) => h("button", {
      type: "button", class: "sheet-row",
      onclick: () => { if (lastLane) { canvas.select(`${lastLane.type_id}:${s.id}`); canvas.showSheet(); } },
    }, [h("span", {}, `${i + 1}. ${s.name}${again(s) ? " (again)" : ""}`)]));
    return {
      ...entityHead(current, { onMore }),
      sections: [aboutSection(current), sheetSection(`Steps · ${list.length}`, ...(list.length ? list : [h("div", { class: "card-meta" }, "No steps yet.")])), deltaLog(log)],
    };
  }

  function inspector(selId) {
    markEdges();
    return selId && frames.has(selId) ? stepSheet(selId) : boardSheet();
  }

  // ---- canvas -----------------------------------------------------------------------
  const addBtn = h("button", { class: "zoom-btn", onclick: (e) => addStepMenu(e.currentTarget) }, "+ Step");
  const playBtn = h("button", { class: "zoom-btn zoom-play", "data-tip": "Play the flow (new tab)", "data-key": "P", "data-tip-place": "above", "aria-label": "Play the flow", onclick: () => play() }, [h("i", { class: "play-tri" }), "Play"]);
  const canvas = createCanvas(container, {
    keymap, win, help: HELP, emptyNote, inspector, onExit: () => navigate("flows"),
    pillExtras: [addBtn, playBtn],
    extraRects: () => lanes.map((l) => l.band).filter(Boolean),
    fitInset: 150,
    onOpen: (id) => { const f = frames.get(id); if (f?.file) win.open(`/design/${f.file}`, "_blank", "noopener"); },
  });
  const unbind = keymap.bind({ p: () => play() }, "board");

  // Number, name, "again", and a chip for links in this type's file to screens outside the flow (the
  // sheet lists them). The name gives way first when the frame is small on screen (CSS container query).
  function caption(step, n, lane) {
    const loose = offFlowOf(step.id, lane.type_id).length;
    const id = `${lane.type_id}:${step.id}`;
    return [
      h("span", { class: "step-num" }, String(n)),
      h("b", { class: "step-name" }, step.name),
      again(step) ? h("span", { class: "step-again" }, "again") : null,
      unlinked.has(step.id) ? h("span", { class: "step-again" }, "no links") : null,
      loose ? h("button", {
        type: "button", class: "step-loose", "data-canvas-ignore": "", "data-tip": loose === 1 ? "A link off the flow" : "Links off the flow",
        onclick: (e) => { e.stopPropagation(); canvas.select(id); canvas.showSheet(); },
      }, `+${loose}`) : null,
    ].filter(Boolean);
  }

  function frameFor(step, lane, n) {
    const id = `${lane.type_id}:${step.id}`;
    const file = step.files[String(lane.type_id)] || null;
    const na = step.na.includes(lane.type_id);
    const key = `${file}|${na}`;
    const old = frames.get(id);
    if (old && frameKey.get(id) === key) {
      (old.el.querySelector(".cap-name") || old.el.querySelector(".board-caption"))?.replaceChildren(...caption(step, n, lane));
      return old;
    }
    const f = createFrame({
      id, file, caption: caption(step, n, lane), width: lane.width, height: lane.height, fixed: true, empty: !file, na,
      sizeNote: "", tools: { onOpen: () => win.open(`/design/${file}`, "_blank", "noopener") },
    });
    f.inert = false; // a missing step is still a step: select it
    f.note = !file; // but its note shrinks like a stub's when small on screen
    f.el.classList.add("board-step");
    f.el.dataset.item = id;
    f.el.style.setProperty("--fw", lane.width);
    f.el.addEventListener("pointerenter", () => hot({ step: stepOf(id) }));
    f.el.addEventListener("pointerleave", () => hot(null));
    frames.set(id, f);
    frameKey.set(id, key);
    return f;
  }

  function layout() {
    // One grid for every lane, from the arrows of all of them, so a step sits in the same place in each.
    const joins = new Map(edges().map((e) => [`${e.from_step}>${e.to_step}`, { from: e.from_step, to: e.to_step }]));
    const grid = flowGrid(steps().map((s) => ({ id: s.id })), [...joins.values()]);
    unlinked = grid.linkedCount ? grid.unlinked : new Set(); // all-unlinked flows would tag every step
    backSet = new Set(grid.back.map(([a, b]) => `${a}>${b}`));
    const items = [];
    lanes = [];
    // One column pitch for every lane (the widest type's), so a step sits in the same column in each lane.
    const widest = Math.max(0, ...(current.lanes || []).map((l) => l.width));
    gap = colGap(widest);
    const pitch = widest + gap;
    const rowGap = Math.round(gap * 0.8); // room for the next row's caption, a label and stubs
    const padX = Math.round(gap * 0.4);
    const padY = Math.round(gap * 0.4);
    const cols = steps().length ? Math.max(...[...grid.cells.values()].map((c) => c.col)) + 1 : 1;
    const backs = grid.back.length;
    let top = 0;
    // No steps: no lane bands either, just the empty note on the plain board.
    (steps().length ? current.lanes || [] : []).forEach((lane) => {
      const rects = new Map();
      let maxY = top + lane.height;
      steps().forEach((s, i) => {
        const { col, row } = grid.cells.get(s.id);
        const x0 = col * pitch;
        // A clear gap above the unlinked row, only when something is linked.
        const apart = grid.linkedCount && grid.unlinked.has(s.id) ? rowGap : 0;
        const y0 = top + row * (lane.height + rowGap) + apart;
        const r = { x0, y0, x1: x0 + lane.width, y1: y0 + lane.height };
        rects.set(s.id, r);
        maxY = Math.max(maxY, r.y1);
        const f = frameFor(s, lane, i + 1);
        f.el.style.setProperty("--fg", gap); // the caption may use the gutter after the frame too
        f.rect = () => r;
        items.push(f);
      });
      const floor = maxY + gap * 0.3;
      const bottom = (backs ? floor + (backs - 1) * gap * 0.08 : maxY) + padY;
      // Every band as wide as the widest lane's columns, so the lanes line up.
      const band = { x0: -padX, y0: top - padY, x1: (cols - 1) * pitch + widest + padX, y1: bottom };
      lanes.push({ lane, top, rects, band, floor });
      top = band.y1 + LANE_GAP + padY;
    });
    while (bands.length < lanes.length) {
      const label = h("div", { class: "board-lane-label" }, [h("b", { class: "board-lane-name" }), h("span", { class: "board-lane-size" })]);
      bands.push(h("div", { class: "board-lane flow-band" }, [label]));
    }
    bands.length = lanes.length;
    lanes.forEach(({ lane, band }, li) => {
      const el = bands[li];
      el.querySelector(".board-lane-name").textContent = lane.name;
      el.querySelector(".board-lane-size").textContent = `${lane.width} × ${lane.height}`;
      Object.assign(el.style, { left: `${band.x0}px`, top: `${band.y0}px`, width: `${band.x1 - band.x0}px`, height: `${band.y1 - band.y0}px` });
    });
    for (const id of [...frames.keys()]) if (!items.some((f) => f.id === id)) { frames.delete(id); frameKey.delete(id); }
    playBtn.hidden = !steps().length; // nothing to play yet
    canvas.setItems(items);
    drawOverlay();
  }

  function heads() {
    const marker = (id) => {
      const m = svgEl("marker", { id, viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "3.2", markerHeight: "3.2", orient: "auto", markerUnits: "strokeWidth" });
      m.appendChild(svgEl("path", { d: "M 0 0.5 L 9 5 L 0 9.5 Z" }));
      return m;
    };
    const defs = svgEl("defs");
    defs.append(marker("flow-head"));
    return defs;
  }

  function drawOverlay() {
    const svg = svgEl("svg", { class: "board-conn flow-conn", "data-canvas-ignore": "" });
    svg.appendChild(heads());
    const labels = [];
    labelSlots = [];
    for (const { lane, rects, floor } of lanes) {
      const own = edges().filter((e) => e.type_id === lane.type_id);
      const list = own.map((e) => ({ id: e.id, from: e.from_step, to: e.to_step, back: backSet.has(`${e.from_step}>${e.to_step}`) }));
      const routes = flowRoutes(rects, list, { gap, floor });
      for (const e of own) {
        const route = routes.get(e.id);
        if (!route) continue;
        const { d, mid } = route;
        const g = svgEl("g", { class: "flow-edge", "data-edge": e.id, "data-from": e.from_step, "data-to": e.to_step });
        g.append(svgEl("path", { class: "conn-hit", d }), svgEl("path", { class: "conn", d, "marker-end": "url(#flow-head)" }));
        g.addEventListener("pointerenter", () => hot({ edge: e.id }));
        g.addEventListener("pointerleave", () => hot(null));
        svg.appendChild(g);
        if (e.label) {
          const el = h("span", {
            class: "flow-edge-label", "data-canvas-ignore": "", "data-edge": e.id, "data-from": e.from_step, "data-to": e.to_step,
            style: { left: `${mid.x}px`, top: `${mid.y}px` },
            onpointerenter: () => hot({ edge: e.id }),
            onpointerleave: () => hot(null),
          }, e.label);
          labels.push(el);
          labelSlots.push({ el, lane: lane.type_id, spots: labelSpots(d, mid) });
        }
      }
    }
    overlaySvg = svg;
    canvas.overlay([...bands, svg, ...labels]);
    placeLabels();
    markEdges();
  }

  // Where a label may sit: the router's spot first, then points along the arrow's own runs (read back
  // from its path: M / L / Q end points), longest runs first.
  function labelSpots(d, mid) {
    const nums = d.match(/-?\d+(?:\.\d+)?/g).map(Number);
    const pts = [];
    for (let i = 0; i + 1 < nums.length; i += 2) pts.push({ x: nums[i], y: nums[i + 1] });
    // "Q cx cy x y" holds a control point before each corner's end point: keep the end points only.
    const verts = [];
    let at = 0;
    for (const cmd of d.match(/[MLQ][^MLQ]*/g)) {
      const n = cmd[0] === "Q" ? 2 : 1;
      verts.push(pts[at + n - 1]);
      at += n;
    }
    const runs = [];
    for (let i = 1; i < verts.length; i++) runs.push([verts[i - 1], verts[i]]);
    runs.sort((a, b) => Math.hypot(b[1].x - b[0].x, b[1].y - b[0].y) - Math.hypot(a[1].x - a[0].x, a[1].y - a[0].y));
    const spots = [mid];
    for (const t of [0.5, 0.3, 0.7, 0.15, 0.85]) {
      for (const [a, b] of runs) spots.push({ x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t });
    }
    return spots;
  }

  // Labels never overlap within a lane: each takes the first spot that is clear of those placed before it;
  // with none, the label hides and shows only while its arrow is hovered. Sizes are screen-sized, so this
  // runs again on every zoom.
  function placeLabels() {
    const s = parseFloat(canvas.world.style.getPropertyValue("--s")) || 1;
    const placed = new Map(); // lane type id -> [box]
    for (const { el, lane, spots } of labelSlots) {
      const w = el.offsetWidth / s;
      const hgt = el.offsetHeight / s;
      const boxes = placed.get(lane) || [];
      placed.set(lane, boxes);
      const clear = (p) => boxes.every((b) => Math.abs(p.x - b.x) >= (w + b.w) / 2 + 2 / s && Math.abs(p.y - b.y) >= (hgt + b.h) / 2 + 2 / s);
      const spot = spots.find(clear);
      el.classList.toggle("is-clipped", !spot);
      const at = spot || spots[0];
      el.style.left = `${at.x}px`;
      el.style.top = `${at.y}px`;
      if (spot) boxes.push({ x: at.x, y: at.y, w, h: hgt });
    }
  }

  // Emphasis: a hovered step or arrow, else the selected step, lights its arrows and fades the rest.
  function hot(what) {
    hovered = what;
    markEdges();
  }

  function markEdges() {
    if (!overlaySvg) return;
    const sel = canvas.selectedId();
    const focus = hovered || (sel ? { step: stepOf(sel) } : null);
    canvas.board.classList.toggle("flow-has-focus", !!focus);
    for (const el of canvas.world.querySelectorAll("[data-edge]")) {
      const lit = !focus ? false
        : focus.edge ? el.dataset.edge === focus.edge
        : Number(el.dataset.from) === focus.step || Number(el.dataset.to) === focus.step;
      el.classList.toggle("is-hot", lit);
    }
  }

  // ---- live data --------------------------------------------------------------------
  function apply(next) {
    if (!next || !next.steps) return;
    current = next;
    layout();
    canvas.refreshInspector();
  }

  layout();

  // Arrow labels need room: when the gutter is too narrow on screen they hide (a hovered arrow still
  // shows its label). The canvas writes --s on the world on every zoom.
  const LABEL_ROOM_PX = 70;
  const roomForLabels = () => {
    const s = parseFloat(canvas.world.style.getPropertyValue("--s")) || 1;
    canvas.board.classList.toggle("flow-labels-off", gap * s < LABEL_ROOM_PX);
    placeLabels();
  };
  const watchZoom = new MutationObserver(roomForLabels);
  watchZoom.observe(canvas.world, { attributes: true, attributeFilter: ["style"] });
  roomForLabels();

  async function data() {
    const [next, nextLog] = await Promise.all([api.getEntity("flow", entity.id), api.entityDeltas("flow", entity.id)]);
    log = nextLog;
    screens = [];
    apply(next);
  }

  // A design file changed: its frames reload, and its links (the arrows) may have changed.
  async function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
    apply(await api.getEntity("flow", entity.id));
  }

  return {
    design, data, elements() {},
    dispose() { watchZoom.disconnect(); unbind(); canvas.dispose(); },
  };
}

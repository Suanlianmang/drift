// board/flow.js — a flow's board: the flow's steps drawn once per screen type, one lane each
// (smallest type first, as the screens board). A step is a screen at that type's size; a screen
// placed twice is two steps, the later one marked "again". The arrows are the real links: every
// /screen/<id> link in a step's file for that type (the server reads them) is an arrow to that screen's
// step, labelled with the link text. A link to a screen outside the flow hangs under its step as a
// chip ("off flow"; the sheet can add it as a step). Play (P) opens the flow in a new tab (ui/play.html).
// Layout is freeform per lane (flowPlace): each lane spaces its steps by its own frame size, the gaps
// are just wide enough for the arrow, its label and the step's caption at the fit scale, and the steps
// with no arrow sit on their own row below the rest, tagged "no links".

import { h } from "/ui/js/dom.js";
import { statusMark } from "/ui/js/board/tiles.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, conditionsSection, deltaLog, entityHead, noteHandlers, notesSection, sheetSection } from "/ui/js/board/inspector-parts.js";
import { flowGrid, flowPlace, flowRoutes } from "/ui/js/board/layout.js";
import { LANE_GAP } from "/ui/js/board/lanes.js";
import { openMenu } from "/ui/js/board/menu.js";
import { openUrl } from "/ui/js/board/view-url.js";
import { dotsIcon, externalIcon } from "/ui/js/icons.js";

const SVG_NS = "http://www.w3.org/2000/svg";
// The scale layout() lays out for (the lanes' width fit): text is screen-sized, so the gaps depend on the scale the layout
// itself decides. Fitting a layout made for a larger scale gives a smaller one, and the reverse, so the
// scale both sides agree on is found by bisection between the zoom floor and 1.
const FIT_LO = 0.02; // zoom.js MIN_SCALE
const FIT_ROUNDS = 14;
const HOVER_MS = 650; // rest time before a hover lights its arrows
const LEAVE_MS = 300; // time off a lit hover before it clears

const HELP = [
  ["/", "Find"],
  ["S", "Switch board"],
  ["[ ]", "Previous / next board"],
  ["⌫", "Back to the list"],
  ["P", "Play the flow (new tab)"],
  ["F", "Fit the lanes' width (top of the board)"],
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
  let notes = [];
  const noteWrites = noteHandlers(api, "flow", entity.id, win);
  let screens = []; // every screen, for the add-step menu
  let lanes = []; // [{lane, top, rects: Map stepId -> rect, band, floor, unit}]
  let grids = new Map(); // lane type id -> flowGrid of that lane's own arrows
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
        file ? h("button", { type: "button", class: "sheet-btn", "data-tip": "Open in new tab", "data-key": "↵", "aria-label": "Open in new tab", onclick: () => win.open(openUrl(file, laneOf(typeId)), "_blank", "noopener") }, externalIcon()) : null,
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
      sections: [aboutSection(current), conditionsSection(current), sheetSection(`Steps · ${list.length}`, ...(list.length ? list : [h("div", { class: "card-meta" }, "No steps yet.")])), notesSection(notes, log, noteWrites), deltaLog(log)],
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
    fitRect: () => startView,
    fitTip: "Fit lanes' width",
    onOpen: (id) => { const f = frames.get(id); if (f?.file) win.open(openUrl(f.file, laneOf(typeOf(id))), "_blank", "noopener"); },
  });
  const unbind = keymap.bind({ p: () => play() }, "board");

  // Number, name, "again", and a chip for links in this type's file to screens outside the flow (the
  // sheet lists them). The name gives way first when the frame is small on screen (CSS container query).
  // Steps with no arrow in this lane (none when the lane has no arrows at all: it would tag every step),
  // and this lane's loop-closing arrows as "from>to".
  function unlinkedIn(typeId) {
    const g = grids.get(typeId);
    return g && g.linkedCount ? g.unlinked : new Set();
  }
  function backIn(typeId) {
    return new Set((grids.get(typeId)?.back || []).map(([a, b]) => `${a}>${b}`));
  }

  function caption(step, n, lane) {
    const loose = offFlowOf(step.id, lane.type_id).length;
    const id = `${lane.type_id}:${step.id}`;
    return [
      h("span", { class: "step-num" }, String(n)),
      h("b", { class: "step-name" }, step.name),
      again(step) ? h("span", { class: "step-again" }, "again") : null,
      unlinkedIn(lane.type_id).has(step.id) ? h("span", { class: "step-again" }, "no links") : null,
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
      sizeNote: "", tools: { onOpen: () => win.open(openUrl(file, lane), "_blank", "noopener") },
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

  // The caption and label widths in screen px, measured in a hidden copy of their markup: per lane,
  // {captionPx: Map stepId -> width, labelPx: Map edgeId -> width}.
  function measureText(laneList) {
    const box = h("div", {});
    box.style.cssText = "position:absolute;visibility:hidden;left:-99999px;top:0";
    const jobs = [];
    for (const lane of laneList) {
      const job = { lane, caps: new Map(), labels: new Map() };
      steps().forEach((st, i) => {
        const name = h("span", { class: "cap-name" }, caption(st, i + 1, lane));
        const cap = h("div", { class: "board-caption" }, [name]);
        cap.style.cssText = "container-type:normal;width:auto;max-width:none;transform:none";
        box.appendChild(h("div", { class: "board-step" }, [cap]));
        job.caps.set(st.id, name);
      });
      for (const e of edges().filter((x) => x.type_id === lane.type_id && x.label)) {
        const el = h("span", { class: "flow-edge-label" }, e.label);
        box.appendChild(el);
        job.labels.set(e.id, el);
      }
      jobs.push(job);
    }
    canvas.board.appendChild(box);
    const out = jobs.map((j) => ({
      captionPx: new Map([...j.caps].map(([id, el]) => [id, el.getBoundingClientRect().width])),
      labelPx: new Map([...j.labels].map(([id, el]) => [id, el.offsetWidth])),
    }));
    box.remove();
    return out;
  }

  // Places every lane at scale s (see flowPlace).
  function placeAt(laneList, measured, s) {
    return flowPlace(laneList.map((lane, i) => ({
      id: lane.type_id,
      grid: grids.get(lane.type_id),
      width: lane.width,
      height: lane.height,
      captionPx: measured[i].captionPx,
      edges: edges().filter((e) => e.type_id === lane.type_id)
        .map((e) => ({ from: e.from_step, to: e.to_step, labelPx: measured[i].labelPx.get(e.id) || 0 })),
    })), { s, laneGap: LANE_GAP });
  }

  let startView = null; // world rect the first view fits (set by layout())
  let started = false;
  function layout() {
    // Each lane is laid out from its own arrows only: a link in one type's file says nothing about another's.
    grids = new Map((current.lanes || []).map((lane) => {
      const joins = new Map(edges().filter((e) => e.type_id === lane.type_id)
        .map((e) => [`${e.from_step}>${e.to_step}`, { from: e.from_step, to: e.to_step }]));
      return [lane.type_id, flowGrid(steps().map((s) => ({ id: s.id })), [...joins.values()])];
    }));
    const items = [];
    lanes = [];
    // No steps: no lane bands either, just the empty note on the plain board.
    const laneList = steps().length ? current.lanes || [] : [];
    if (laneList.length) {
      const measured = measureText(laneList);
      const union = (placed) => ({
        x0: Math.min(...placed.map((p) => p.band.x0)), y0: Math.min(...placed.map((p) => p.band.y0)),
        x1: Math.max(...placed.map((p) => p.band.x1)), y1: Math.max(...placed.map((p) => p.band.y1)),
      });
      // Laid out for the scale at which the lanes fit the window's width; the height may run past it
      // (the board scrolls), so the rows keep their room however many there are.
      const wide = (r) => ({ x0: r.x0, x1: r.x1, y0: r.y0, y1: r.y0 + 1 });
      let lo = FIT_LO;
      let hi = 1;
      for (let round = 0; round < FIT_ROUNDS; round++) {
        const mid = (lo + hi) / 2;
        if (canvas.fitScale(wide(union(placeAt(laneList, measured, mid)))) >= mid) lo = mid;
        else hi = mid;
      }
      const placed = placeAt(laneList, measured, lo);
      // The first view shows the top of the board at that scale: as much height as the window holds
      // (fitScale of a 1 × 1000 rect is the free height / 1000).
      const all = union(placed);
      const tall = canvas.fitScale({ x0: 0, y0: 0, x1: 1, y1: 1000 }) * 1000 / lo;
      startView = { ...all, y1: Math.min(all.y1, all.y0 + tall) };
      placed.forEach((p, li) => {
        const lane = laneList[li];
        steps().forEach((st, i) => {
          const f = frameFor(st, lane, i + 1);
          const r = p.rects.get(st.id);
          f.el.style.setProperty("--fg", p.room.get(st.id)); // the caption may use the room up to the next step
          f.rect = () => r;
          items.push(f);
        });
        lanes.push({ lane, top: p.top, rects: p.rects, band: p.band, floor: p.floor, unit: p.unit });
      });
    }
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
    if (!started && startView) {
      started = true;
      canvas.refit(startView);
    }
    drawOverlay();
  }

  function heads() {
    const marker = (id) => {
      const m = svgEl("marker", { id, viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "3.2", markerHeight: "3.2", orient: "auto", markerUnits: "strokeWidth" });
      m.appendChild(svgEl("path", { d: "M 0 0.5 L 9 5 L 0 9.5 Z" }));
      return m;
    };
    const defs = svgEl("defs");
    defs.append(marker("flow-head"), marker("flow-head-dim"));
    return defs;
  }

  function drawOverlay() {
    const svg = svgEl("svg", { class: "board-conn flow-conn", "data-canvas-ignore": "" });
    svg.appendChild(heads());
    const labels = [];
    labelSlots = [];
    for (const { lane, rects, floor, unit } of lanes) {
      const own = edges().filter((e) => e.type_id === lane.type_id);
      const list = own.map((e) => ({ id: e.id, from: e.from_step, to: e.to_step, back: backIn(lane.type_id).has(`${e.from_step}>${e.to_step}`) }));
      // The row of steps with no links sits below the arrows: leave it out so no detour dips under it.
      const linkedRects = new Map([...rects].filter(([id]) => !unlinkedIn(lane.type_id).has(id)));
      const routes = flowRoutes(linkedRects, list, { gap: unit, floor, bundle: true });
      // Bundled arrows into one step share their last run: one label per to-step and text.
      const labelled = new Set();
      for (const e of own) {
        const route = routes.get(e.id);
        if (!route) continue;
        const { d, mid } = route;
        const g = svgEl("g", { class: "flow-edge", "data-edge": e.id, "data-from": e.from_step, "data-to": e.to_step });
        g.append(svgEl("path", { class: "conn-hit", d }), svgEl("path", { class: "conn", d, "marker-end": "url(#flow-head)" }));
        g.addEventListener("pointerenter", () => hot({ edge: e.id }));
        g.addEventListener("pointerleave", () => hot(null));
        svg.appendChild(g);
        const labelKey = `${e.to_step}|${e.label}`;
        if (e.label && !labelled.has(labelKey)) {
          labelled.add(labelKey);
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

  // Labels never overlap within a lane, nor a frame of it (with its caption above, 36 screen px): each
  // takes the first spot that is clear of those placed before it; with none, the label hides and shows only while its arrow is hovered. Sizes are screen-sized, so this
  // runs again on every zoom.
  function placeLabels() {
    const s = parseFloat(canvas.world.style.getPropertyValue("--s")) || 1;
    const placed = new Map(); // lane type id -> [box]
    for (const { el, lane, spots } of labelSlots) {
      const w = el.offsetWidth / s;
      const hgt = el.offsetHeight / s;
      const boxes = placed.get(lane) || [];
      placed.set(lane, boxes);
      const frameRects = (lanes.find((l) => l.lane.type_id === lane)?.rects || new Map()).values();
      const caps = [...frameRects].map((r) => ({ x0: r.x0, x1: r.x1, y0: r.y0 - 36 / s, y1: r.y1 }));
      const offFrames = (p) => caps.every((r) => p.x + w / 2 <= r.x0 || p.x - w / 2 >= r.x1 || p.y + hgt / 2 <= r.y0 || p.y - hgt / 2 >= r.y1);
      const clear = (p) => offFrames(p) && boxes.every((b) => Math.abs(p.x - b.x) >= (w + b.w) / 2 + 2 / s || Math.abs(p.y - b.y) >= (hgt + b.h) / 2 + 2 / s);
      const spot = spots.find(clear);
      el.classList.toggle("is-clipped", !spot);
      const at = spot || spots[0];
      el.style.left = `${at.x}px`;
      el.style.top = `${at.y}px`;
      if (spot) boxes.push({ x: at.x, y: at.y, w, h: hgt });
    }
  }

  // Emphasis: a hovered step or arrow, else the selected step, lights its arrows and fades the rest.
  // A hover lights only once the pointer has rested HOVER_MS on it, and a lit hover stays until the
  // pointer has been off it for LEAVE_MS or rested on another: passing over the board, or from a step
  // onto its arrows and labels, does not flicker.
  let hoverTimer = 0;
  const sameHover = (a, b) => (a && b ? a.step === b.step && a.edge === b.edge : a === b);
  function hot(what) {
    win.clearTimeout(hoverTimer);
    if (sameHover(what, hovered)) return;
    hoverTimer = win.setTimeout(() => { hovered = what; markEdges(); }, what ? HOVER_MS : LEAVE_MS);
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
    // Lit arrows draw over the faded ones they share runs with (bundled arrows overlap).
    for (const g of overlaySvg.querySelectorAll(".flow-edge.is-hot")) overlaySvg.appendChild(g);
  }

  // ---- live data --------------------------------------------------------------------
  function apply(next) {
    if (!next || !next.steps) return;
    current = next;
    layout();
    canvas.refreshInspector();
  }

  layout();

  // Labels are screen-sized, so they are placed again on every zoom (the canvas writes --s on the world).
  const watchZoom = new MutationObserver(placeLabels);
  watchZoom.observe(canvas.world, { attributes: true, attributeFilter: ["style"] });
  placeLabels();

  async function data() {
    const [next, nextLog, nextNotes] = await Promise.all([
      api.getEntity("flow", entity.id), api.entityDeltas("flow", entity.id), api.listNotes("flow", entity.id),
    ]);
    log = nextLog;
    notes = nextNotes;
    screens = [];
    apply(next);
  }

  // A design file changed: its frames reload, and its links (the arrows) may have changed.
  async function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
    apply(await api.getEntity("flow", entity.id));
  }

  api.listNotes("flow", entity.id).then((rows) => { notes = rows; canvas.refreshInspector(); })
    .catch((err) => win.alert(`Failed to load notes: ${err.message}`));

  return {
    design, data, elements() {},
    dispose() { win.clearTimeout(hoverTimer); watchZoom.disconnect(); unbind(); canvas.dispose(); },
  };
}

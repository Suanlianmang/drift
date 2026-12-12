// board/flow.js — a flow's board: the flow graph drawn once per screen type, one lane each
// (smallest type first, as the screens board). A step is a screen at that type's size; a screen
// placed twice is two steps, the later one marked "again". Arrows join steps: solid when the
// from-step's file for that type links /screen/<to>, dashed amber when it does not ("not wired").
// A link in a file that no arrow covers hangs under its step as a dotted stub ("off flow" or
// "no arrow"). Drag from a step's handle (right edge) onto another step to draw an arrow.
// Click an arrow for its sheet. Play (P) opens the flow in a new tab (ui/play.html).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, deltaLog, entityHead, sheetSection } from "/ui/js/board/inspector-parts.js";
import { flowArrowPath, flowGrid } from "/ui/js/board/layout.js";
import { LANE_GAP } from "/ui/js/board/lanes.js";
import { openMenu } from "/ui/js/board/menu.js";
import { closeIcon, dotsIcon, externalIcon } from "/ui/js/icons.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const ROW_GAP = 220; // world px between a step's bottom and the next row's top (room for stubs)
const LANE_PAD = 90; // band padding around a lane's steps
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
  ["Click", "Select a step or an arrow"],
  ["Drag a step's handle", "Draw an arrow to another step"],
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

const wiredText = { true: "wired", false: "not wired", null: "no file" };

export function createFlowBoard(container, { entity, deltas, api, keymap, navigate, rerender, win = window }) {
  let current = entity;
  let log = deltas;
  let screens = []; // every screen, for the add-step menu
  let selEdge = null; // the selected arrow's id (the canvas selects frames only)
  let lanes = []; // [{lane, top, rects: Map stepId -> rect, band}]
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
  const stepById = (id) => steps().find((s) => s.id === id);
  const stepNo = (id) => steps().findIndex((s) => s.id === id) + 1;
  const laneOf = (typeId) => (current.lanes || []).find((l) => l.type_id === typeId);
  const again = (step) => steps().some((s) => s.screen_id === step.screen_id && s.position < step.position);

  function play(stepId = null, typeId = null) {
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
  const tag = (wired) => h("span", { class: `flow-tag ${wired === true ? "is-wired" : wired === false ? "is-unwired" : ""}` }, wiredText[wired]);

  function removeBtn(tip, fn) {
    return h("button", { type: "button", class: "sheet-btn", "data-tip": tip, "aria-label": tip, onclick: fn }, closeIcon());
  }

  function edgeSheet(edge) {
    const a = stepById(edge.from_step);
    const b = stepById(edge.to_step);
    const label = h("input", {
      class: "flow-label-input", value: edge.label || "", placeholder: "Label (e.g. paid)", maxLength: 60,
      onchange: (e) => write("label arrow", () => api.setFlowEdgeLabel(current.id, edge.id, e.target.value)),
      onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); },
    });
    const files = (current.lanes || []).map((lane) => {
      const file = a.files[String(lane.type_id)];
      const wired = edge.wired[String(lane.type_id)];
      return h("div", { class: "sheet-row is-static" }, [
        h("span", {}, `${lane.name} · ${file || "no file"}`),
        wired === true ? h("span", { class: "flow-tag is-wired" }, `links /screen/${b.screen_id}`) : tag(wired),
      ]);
    });
    return {
      title: `${a.name} → ${b.name}`,
      subtitle: `Arrow · step ${stepNo(a.id)} to step ${stepNo(b.id)}`,
      chips: [],
      sections: [
        sheetSection("In the files", ...files),
        sheetSection("Label", label),
        sheetSection("", h("div", { class: "card-actions" }, [
          h("button", { class: "btn", onclick: () => { selEdge = null; write("remove arrow", () => api.removeFlowEdge(current.id, edge.id)); } }, "Remove arrow"),
        ])),
      ],
    };
  }

  function stepMore(step, n) {
    const more = h("button", {
      type: "button", class: "sheet-btn", "data-tip": "More actions", "aria-label": "More actions",
      onclick: () => openMenu({
        anchor: more, keymap, win,
        items: [
          { label: "Move earlier", key: "earlier", disabled: n <= 1, action: () => write("move step", () => api.moveFlowStep(current.id, step.id, n - 2)) },
          { label: "Move later", key: "later", disabled: n >= steps().length, action: () => write("move step", () => api.moveFlowStep(current.id, step.id, n)) },
          "sep",
          { label: "Remove step", key: "remove", danger: true, action: () => write("remove step", () => api.removeFlowStep(current.id, step.id)) },
        ],
      }),
    }, dotsIcon());
    return more;
  }

  function stepSheet(itemId) {
    const step = stepById(stepOf(itemId));
    const typeId = typeOf(itemId);
    const lane = laneOf(typeId);
    const outs = edges().filter((e) => e.from_step === step.id);
    const arrowRows = outs.map((e) => {
      const b = stepById(e.to_step);
      return h("div", { class: "sheet-row is-static flow-row" }, [
        h("button", { type: "button", class: "flow-link", onclick: () => selectEdge(e.id) }, `→ ${b.name}${e.label ? ` “${e.label}”` : ""}`),
        tag(e.wired[String(typeId)]),
        removeBtn("Remove arrow", () => write("remove arrow", () => api.removeFlowEdge(current.id, e.id))),
      ]);
    });
    const strays = (current.strays || []).filter((x) => x.step_id === step.id && x.type_id === typeId);
    const strayRows = strays.map((x) => {
      const target = steps().find((s) => s.screen_id === x.screen_id && s.id !== step.id);
      const action = x.in_flow && target
        ? h("button", { class: "btn", onclick: () => write("draw arrow", () => api.addFlowEdge(current.id, { from_step: step.id, to_step: target.id })) }, "Draw arrow")
        : x.name
          ? h("button", { class: "btn", onclick: () => write("add step", () => api.addFlowStep(current.id, { screen_id: x.screen_id, after: step.id })) }, "Add as step")
          : null;
      return h("div", { class: "sheet-row is-static flow-row" }, [
        h("span", {}, `→ ${x.name || `screen #${x.screen_id} (missing)`}`),
        h("span", { class: "flow-tag" }, x.in_flow ? "no arrow" : "off flow"),
        action,
      ]);
    });
    const file = step.files[String(typeId)];
    const n = stepNo(step.id);
    return {
      title: step.name,
      subtitle: `Step ${n} of ${steps().length} · ${lane?.name || ""}`,
      chips: [h("span", { class: "sheet-chip" }, step.status)],
      tools: [
        file ? h("button", { type: "button", class: "sheet-btn", "data-tip": "Open in new tab", "data-key": "↵", "aria-label": "Open in new tab", onclick: () => win.open(`/design/${file}`, "_blank", "noopener") }, externalIcon()) : null,
        stepMore(step, n),
      ].filter(Boolean),
      sections: [
        sheetSection(`Arrows out · ${outs.length}`, ...(outs.length ? arrowRows : [h("div", { class: "card-meta" }, "None. Drag the step's handle onto another step.")])),
        strays.length ? sheetSection("Links with no arrow", ...strayRows) : null,
        sheetSection("Step", h("div", { class: "card-actions" }, [
          h("button", { class: "btn", onclick: () => play(step.id, typeId) }, "Play from here"),
          h("button", { class: "btn", onclick: () => navigate("screen", { id: step.screen_id }) }, "Open screen"),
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
    if (selId && frames.has(selId)) {
      selEdge = null;
      markEdges();
      return stepSheet(selId);
    }
    const edge = selEdge && edges().find((e) => e.id === selEdge);
    if (edge) return edgeSheet(edge);
    return boardSheet();
  }

  function selectEdge(id) {
    canvas.select(null);
    selEdge = id;
    markEdges();
    canvas.showSheet();
    canvas.refreshInspector();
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

  const bands = []; // lane band elements (with labels)
  let overlaySvg = null;
  let dragLine = null; // the arrow being drawn: {from: itemId, path}

  function caption(step, n) {
    return [
      h("span", { class: "step-num" }, String(n)),
      h("b", {}, step.name),
      again(step) ? h("span", { class: "step-again" }, "again") : null,
    ].filter(Boolean);
  }

  function handle(itemId) {
    return h("span", {
      class: "flow-handle", "data-canvas-ignore": "", "data-tip": "Drag onto a step to draw an arrow", "aria-label": "Draw an arrow",
      onpointerdown: (e) => startArrow(e, itemId),
    });
  }

  function frameFor(step, lane, n) {
    const id = `${lane.type_id}:${step.id}`;
    const file = step.files[String(lane.type_id)] || null;
    const na = step.na.includes(lane.type_id);
    const key = `${file}|${na}`;
    const old = frames.get(id);
    if (old && frameKey.get(id) === key) {
      (old.el.querySelector(".cap-name") || old.el.querySelector(".board-caption"))?.replaceChildren(...caption(step, n));
      return old;
    }
    const details = () => { canvas.select(id); canvas.showSheet(); };
    const f = createFrame({
      id, file, caption: caption(step, n), width: lane.width, height: lane.height, fixed: true, empty: !file, na,
      sizeNote: "", tools: { onOpen: () => win.open(`/design/${file}`, "_blank", "noopener"), onDetails: details },
    });
    f.inert = false; // a missing step is still a step: select it, draw arrows from it
    f.note = !file; // but its note shrinks like a stub's when small on screen
    f.el.classList.add("board-step");
    f.el.dataset.item = id;
    f.el.appendChild(handle(id));
    frames.set(id, f);
    frameKey.set(id, key);
    return f;
  }

  function layout() {
    const grid = flowGrid(steps().map((s) => ({ id: s.id })), edges().map((e) => ({ from: e.from_step, to: e.to_step })));
    const items = [];
    lanes = [];
    let top = 0;
    // One column pitch for every lane (the widest type's), so a step sits in the same column in each lane.
    const widest = Math.max(0, ...(current.lanes || []).map((l) => l.width));
    const pitch = widest + colGap(widest);
    (current.lanes || []).forEach((lane, li) => {
      const rects = new Map();
      let maxY = 0;
      let maxX = 0;
      steps().forEach((s, i) => {
        const { col, row } = grid.cells.get(s.id);
        const x0 = col * pitch;
        const y0 = top + row * (lane.height + ROW_GAP);
        const r = { x0, y0, x1: x0 + lane.width, y1: y0 + lane.height };
        rects.set(s.id, r);
        maxY = Math.max(maxY, r.y1);
        maxX = Math.max(maxX, r.x1);
        const f = frameFor(s, lane, i + 1);
        f.rect = () => r;
        items.push(f);
      });
      const hasBack = grid.back.length > 0;
      const bottom = (steps().length ? maxY : top + lane.height) + (hasBack ? 200 : 110);
      const band = { x0: -LANE_PAD, y0: top - LANE_PAD, x1: Math.max(maxX, lane.width) + LANE_PAD, y1: bottom };
      lanes.push({ lane, top, rects, band, floor: maxY + 150 });
      if (!bands[li]) {
        const label = h("div", { class: "board-lane-label" }, [h("b", { class: "board-lane-name" }), " ", h("span", { class: "board-lane-size" })]);
        bands[li] = h("div", { class: "board-lane flow-band" }, [label]);
      }
      const el = bands[li];
      el.querySelector(".board-lane-name").textContent = lane.name;
      el.querySelector(".board-lane-size").textContent = `${lane.width} × ${lane.height}`;
      Object.assign(el.style, { left: `${band.x0}px`, top: `${band.y0}px`, width: `${band.x1 - band.x0}px`, height: `${band.y1 - band.y0}px` });
      top = band.y1 + LANE_GAP + LANE_PAD;
    });
    bands.length = (current.lanes || []).length;
    for (const id of [...frames.keys()]) if (!items.some((f) => f.id === id)) { frames.delete(id); frameKey.delete(id); }
    canvas.setItems(items);
    drawOverlay();
  }

  function drawOverlay() {
    const svg = svgEl("svg", { class: "board-conn flow-conn", "data-canvas-ignore": "" });
    const labels = [];
    for (const { lane, rects, floor } of lanes) {
      const t = String(lane.type_id);
      for (const e of edges()) {
        const a = rects.get(e.from_step);
        const b = rects.get(e.to_step);
        if (!a || !b) continue;
        const { d, mid } = flowArrowPath(a, b, { floor });
        const wired = e.wired[t];
        const cls = wired === true ? "is-wired" : "is-unwired";
        const g = svgEl("g", { class: `flow-edge ${cls}`, "data-edge": e.id });
        g.append(svgEl("path", { class: "conn-hit", d }), svgEl("path", { class: `conn ${cls}`, d }));
        g.addEventListener("click", (ev) => { ev.stopPropagation(); selectEdge(e.id); });
        svg.appendChild(g);
        if (e.label) {
          labels.push(h("button", {
            type: "button", class: `flow-edge-label ${cls}`, "data-canvas-ignore": "", "data-edge": e.id,
            style: { left: `${mid.x}px`, top: `${mid.y}px` },
            onclick: (ev) => { ev.stopPropagation(); selectEdge(e.id); },
          }, e.label));
        }
      }
      // Stubs: links in this lane's files that no arrow covers, listed under their step.
      const byStep = new Map();
      for (const x of current.strays || []) {
        if (x.type_id !== lane.type_id) continue;
        if (!byStep.has(x.step_id)) byStep.set(x.step_id, []);
        byStep.get(x.step_id).push(x);
      }
      for (const [stepId, list] of byStep) {
        const r = rects.get(stepId);
        if (!r) continue;
        const x = (r.x0 + r.x1) / 2;
        svg.appendChild(svgEl("path", { class: "conn-off", d: `M ${x} ${r.y1 + 18} L ${x} ${r.y1 + 70}` }));
        labels.push(h("button", {
          type: "button", class: "flow-off-label", "data-canvas-ignore": "",
          style: { left: `${x}px`, top: `${r.y1 + 70}px` },
          onclick: (ev) => { ev.stopPropagation(); canvas.select(`${lane.type_id}:${stepId}`); canvas.showSheet(); },
        }, list.map((s) => h("span", {}, `→ ${s.name || `screen #${s.screen_id}`} · ${s.in_flow ? "no arrow" : "off flow"}`))));
      }
    }
    overlaySvg = svg;
    canvas.overlay([...bands, svg, ...labels]);
    markEdges();
  }

  function markEdges() {
    if (!overlaySvg) return;
    for (const el of canvas.world.querySelectorAll("[data-edge]")) el.classList.toggle("is-sel", Number(el.dataset.edge) === selEdge);
  }

  // ---- drawing an arrow -------------------------------------------------------------
  function startArrow(e, fromId) {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const lane = lanes.find((l) => l.lane.type_id === typeOf(fromId));
    const a = lane?.rects.get(stepOf(fromId));
    if (!a) return;
    const path = svgEl("path", { class: "conn is-drawing" });
    overlaySvg.appendChild(path);
    canvas.board.classList.add("is-dragging");
    dragLine = { fromId, path, a };
    const move = (ev) => {
      const p = canvas.toWorld(ev.clientX, ev.clientY);
      const y = (a.y0 + a.y1) / 2;
      path.setAttribute("d", `M ${a.x1} ${y} L ${p.x} ${p.y}`);
      for (const f of frames.values()) f.el.classList.toggle("is-target", f.el.contains(targetAt(ev)) && f.id !== fromId);
    };
    const up = (ev) => {
      win.removeEventListener("pointermove", move);
      win.removeEventListener("pointerup", up);
      canvas.board.classList.remove("is-dragging");
      path.remove();
      for (const f of frames.values()) f.el.classList.remove("is-target");
      dragLine = null;
      const hit = targetAt(ev)?.closest?.(".board-step");
      const toId = hit?.dataset.item;
      if (!toId || toId === fromId || stepOf(toId) === stepOf(fromId)) return;
      write("draw arrow", () => api.addFlowEdge(current.id, { from_step: stepOf(fromId), to_step: stepOf(toId) }));
    };
    win.addEventListener("pointermove", move);
    win.addEventListener("pointerup", up);
  }

  function targetAt(ev) {
    return win.document.elementFromPoint(ev.clientX, ev.clientY);
  }

  // ---- live data --------------------------------------------------------------------
  function apply(next) {
    if (!next || !next.steps) return;
    current = next;
    if (selEdge && !edges().some((e) => e.id === selEdge)) selEdge = null;
    layout();
    canvas.refreshInspector();
  }

  layout();

  async function data() {
    const [next, nextLog] = await Promise.all([api.getEntity("flow", entity.id), api.entityDeltas("flow", entity.id)]);
    log = nextLog;
    screens = [];
    apply(next);
  }

  // A design file changed: its frames reload, and its links may have changed (wiring, stubs).
  async function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
    apply(await api.getEntity("flow", entity.id));
  }

  return {
    design, data, elements() {},
    dispose() { unbind(); canvas.dispose(); },
  };
}

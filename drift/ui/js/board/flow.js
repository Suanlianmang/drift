// board/flow.js — a flow's board: its screens as numbered steps left to right,
// in link order, joined by connectors. Built on the generic canvas (d-055).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, deltaLog, entityHead, sheetSection } from "/ui/js/board/inspector-parts.js";
import { variantCaption } from "/ui/js/board/lanes.js";
import { externalIcon } from "/ui/js/icons.js";
import { connectorPath, rowLayout } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const STEP_GAP = 220;

const HELP = [
  ["/", "Find"],
  ["S", "Switch board"],
  ["[ ]", "Previous / next board"],
  ["\u232b", "Back to the list"],
  ["F", "Fit all steps"],
  ["1", "Actual size (selected step, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide board details"],
  ["\u21b5", "Open selected in new tab"],
  ["Esc", "Leave focus, close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Select a step"],
  ["Dbl-click, double-tap", "Focus a step"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

function captionNodes(screen, n) {
  return [
    h("span", { class: "step-num" }, String(n)),
    h("b", {}, screen.name),
    h("span", { class: `st status-${screen.status}` }, screen.status),
  ];
}

function connectors(rects) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "board-conn");
  rects.slice(1).forEach((b, i) => {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("class", "conn");
    path.setAttribute("d", connectorPath(rects[i], b));
    svg.appendChild(path);
  });
  return svg;
}

export function createFlowBoard(container, { entity, deltas, api, keymap, navigate, rerender, win = window }) {
  let current = entity;
  let log = deltas;
  let order = []; // step frames in link order
  let rects = [];
  const frames = new Map(); // item id -> frame
  const screens = new Map(); // item id -> screen

  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "No screens in this flow"),
    h("p", {}, "Link screens to build the steps."),
    h("code", { "data-canvas-ignore": "" }, `drift flows link --id ${entity.id} --screen N`),
  ]);

  function onMore(anchor) {
    openMenu({ anchor, keymap, win, items: entityActions("flow", current, { api, win, navigate, onBoard: true }) });
  }

  async function run(verb, fn) {
    try {
      await fn();
    } catch (err) {
      win.alert(`Failed to ${verb}: ${err.message}`);
      await rerender();
    }
  }

  function stepSection(screen, n) {
    return sheetSection(`Step ${n} of ${order.length}`, h("div", { class: "card-actions" }, [
      h("button", { class: "btn", onclick: () => navigate("screen", { id: screen.id }) }, "Open screen"),
      h("button", { class: "btn", onclick: () => run("unlink screen", () => api.unlinkScreen("flow", current.id, screen.id)) }, "Unlink"),
    ]));
  }

  function variantRow(v, index) {
    const isSelected = v.file === current.selected_file;
    const caption = variantCaption({ ordinal: index + 1, label: v.label, file: v.file });
    return h("div", { class: "sheet-row is-static" }, [
      h("span", {}, caption),
      isSelected ? h("span", { class: "sheet-chip chosen" }, "Chosen") : null,
      isSelected ? null : h("button", { type: "button", class: "btn", onclick: () => run("select variant", () => api.selectVariant(v.id)) }, "Select"),
      h("button", { type: "button", class: "sheet-btn", "data-tip": "Open in new tab", "aria-label": "Open in new tab", onclick: () => win.open(`/design/${v.file}`, "_blank", "noopener") }, externalIcon()),
    ]);
  }

  function variantsSection() {
    const list = current.variants || [];
    return sheetSection(
      `Variants \u00b7 ${list.length}`,
      list.length ? h("div", { class: "variant-list" }, list.map((v, i) => variantRow(v, i))) : h("div", { class: "card-meta" }, "No variants yet."),
    );
  }

  function inspector(selId) {
    const screen = screens.get(selId);
    if (screen) {
      const n = order.findIndex((f) => f.id === selId) + 1;
      return { title: screen.name, chips: [h("span", { class: "sheet-chip" }, screen.status)], sections: [stepSection(screen, n), variantsSection(), deltaLog(log)] };
    }
    return { ...entityHead(current, { onMore }), sections: [aboutSection(current), variantsSection(), deltaLog(log)] };
  }

  const canvas = createCanvas(container, {
    keymap, win, help: HELP, emptyNote, inspector, onExit: () => navigate("flows"),
    onOpen: (id) => { const screen = screens.get(id); if (screen?.selected_file) win.open(`/design/${screen.selected_file}`, "_blank", "noopener"); },
  });

  function layout() {
    rects = rowLayout(order.map((f) => f.height), { gap: STEP_GAP });
    order.forEach((f, i) => { f.rect = () => rects[i]; });
    canvas.overlay(rects.length > 1 ? [connectors(rects)] : []);
  }

  function relayout() {
    layout();
    for (const f of order) canvas.place(f.id);
  }

  function stepFrame(screen, n) {
    const id = `screen:${screen.id}`;
    screens.set(id, screen);
    const old = frames.get(id);
    if (old && old.file === (screen.selected_file || null)) {
      old.cap.replaceChildren(...captionNodes(screen, n));
      old.el.dataset.step = n;
      return old;
    }
    const f = createFrame({ id, file: screen.selected_file, caption: captionNodes(screen, n), onMeasured: relayout });
    f.el.classList.add("board-step");
    f.el.dataset.screenId = screen.id;
    f.el.dataset.step = n;
    frames.set(id, f);
    return f;
  }

  function sync(list) {
    const ids = new Set(list.map((s) => `screen:${s.id}`));
    for (const id of [...frames.keys()]) {
      if (ids.has(id)) continue;
      frames.delete(id);
      screens.delete(id);
    }
    order = list.map((s, i) => stepFrame(s, i + 1));
    layout();
    canvas.setItems(order);
  }

  sync(current.screens || []);

  async function data() {
    const [next, nextLog] = await Promise.all([api.getEntity("flow", entity.id), api.entityDeltas("flow", entity.id)]);
    if (!next) return;
    current = next;
    log = nextLog;
    sync(next.screens || []);
  }

  function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
  }

  return { design, data, elements() {}, dispose: canvas.dispose };
}

// board/components-board.js — the Components tab: one board, no detail page. Every component is a
// lane (a band with its label hung left, like a screen type on the screens board), stacked top to
// bottom in the saved list order. A lane holds that component's variants as live frames, left to
// right in creation order, each sized to its content (frame.js fit). Live: hover, press, focus
// and typing work inside the frames. The iframe takes the pointer, so a variant is selected
// through its caption and a component through its lane label; either opens the side sheet.

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, deltaLog, entityHead, structureSection } from "/ui/js/board/inspector-parts.js";
import { createLane } from "/ui/js/board/lane.js";
import { LANE_GAP, stackLanes, variantCaption } from "/ui/js/board/lanes.js";
import { LANE_PAD } from "/ui/js/board/arrange.js";
import { openMenu } from "/ui/js/board/menu.js";
import { chooseVariant, variantSheet, variantsSection } from "/ui/js/board/variant-sheet.js";

const HELP = [
  ["/", "Find"],
  ["F", "Fit all lanes"],
  ["1", "Actual size (selected frame, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide component details"],
  ["Esc", "Leave focus, close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click caption", "Select a variant"],
  ["Click name", "Component details"],
  ["Dbl-click caption, double-tap", "Focus a frame"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

// The smallest a lane gets: the "no variant" stub's size, and the floor under a lane of tiny frames.
const LANE_FLOOR_W = 240;
const LANE_FLOOR_H = 120;

// The decision log of every component, as a Map of component id -> deltas.
export async function loadComponentLogs(api, list) {
  const pairs = await Promise.all(list.map(async (c) => [c.id, await api.entityDeltas("component", c.id)]));
  return new Map(pairs);
}

export function createComponentsBoard(container, { components, logs, focus = null, api, keymap, rerender, navigate, win = window }) {
  let list = components;
  let log = logs;
  let lanes = []; // one per component, in list order
  const rows = new Map(); // component id -> { lane, label }
  const frames = new Map(); // item id -> variant frame
  const entries = new Map(); // item id -> { variant, component }
  // The component the sheet shows when no variant is selected: the last one picked, else the first.
  let activeId = null;
  // Ids of the first sync's frames that have not reported their size yet; when the last one does,
  // the canvas fits once more (d-080). null once done.
  let unmeasured = null;

  const componentOf = (id) => list.find((c) => c.id === id) || null;
  const captionOf = (c, v) => variantCaption({ ordinal: c.variants.indexOf(v) + 1, label: v.label, file: v.file });
  const logOf = (c) => log.get(c.id) || [];

  function restack() {
    if (!lanes.length) return;
    // A band holds the pad on both sides, so the gap between bands is LANE_GAP less both pads. The first
    // lane stays put and the others stack below it, so a lane that grows pushes the ones under it.
    const tops = stackLanes(lanes.map((l) => l.box()), { anchor: 0, anchorTop: 0, gap: LANE_GAP - 2 * LANE_PAD });
    lanes.forEach((l, k) => l.place(tops[k]));
    for (const l of lanes) for (const it of l.items()) canvas.place(it.id);
  }

  function measured(id) {
    lanes.find((l) => l.has(id))?.relayout();
    if (unmeasured) unmeasured.delete(id);
    refitWhenMeasured();
  }

  // The first fit ran before the frames knew their sizes: fit again, onto the focused lane if the route named one.
  function refitWhenMeasured() {
    if (!unmeasured || unmeasured.size > 0) return;
    unmeasured = null;
    const row = rows.get(activeFocus);
    canvas.refit(row ? row.lane.band() : null);
  }

  // ---- side sheet -------------------------------------------------------------
  function showComponent(id) {
    activeId = id;
    canvas.select(null);
    canvas.showSheet();
  }

  function pickVariant(c, variantItemId) {
    activeId = c.id;
    canvas.select(variantItemId);
    canvas.showSheet();
  }

  function onPick(id) {
    const entry = entries.get(id);
    if (entry) pickVariant(entry.component, id);
  }

  function sheetForVariant({ variant, component }) {
    return variantSheet({
      variant, caption: captionOf(component, variant), chosen: variant.file === component.selected_file,
      onSelect: () => chooseVariant(api, variant, { win, rerender }),
      sections: [deltaLog(logOf(component))],
    });
  }

  function sheetForComponent(c) {
    const onMore = (anchor) => openMenu({ anchor, keymap, win, items: entityActions("component", c, { api, win, navigate, onBoard: true }) });
    const variantRows = (c.variants || []).length
      ? variantsSection({
        variants: c.variants, caption: (v) => captionOf(c, v), selectedFile: c.selected_file, meta: () => null,
        onPick: (v) => pickVariant(c, `variant:${v.id}`),
      })
      : null;
    return { ...entityHead(c, { onMore }), sections: [aboutSection(c), variantRows, structureSection(c, new Map()), deltaLog(logOf(c))] };
  }

  function inspector(selId) {
    const entry = entries.get(selId);
    if (entry) return sheetForVariant(entry);
    const c = componentOf(activeId) || list[0];
    return c ? sheetForComponent(c) : { title: "Components", sections: [] };
  }

  // ---- lanes and frames ---------------------------------------------------------
  function drawLabel(label, c) {
    const count = (c.variants || []).length;
    label.replaceChildren(
      h("b", { class: "board-lane-name" }, c.name), " ",
      h("span", { class: "board-lane-size" }, c.status), " ",
      h("span", { class: "board-lane-count" }, `${count} ${count === 1 ? "variant" : "variants"}`),
      ...(c.needs_review ? [" ", h("span", { class: "rv" }, "needs review")] : []),
    );
  }

  // The stub of a component without a variant: inert (background), so it is never selected.
  function emptyStub(id) {
    const f = createFrame({ id: `empty:${id}`, file: null, caption: null, width: LANE_FLOOR_W, height: LANE_FLOOR_H, onMeasured() {} });
    f.inert = true;
    return f;
  }

  function laneFor(c) {
    let row = rows.get(c.id);
    if (!row) {
      const label = h("div", {
        class: "board-lane-label lane-pick", role: "button", tabIndex: 0, "data-canvas-ignore": "",
        onclick: () => showComponent(c.id),
        onkeydown: (e) => { if (e.key === "Enter") showComponent(c.id); },
      });
      const lane = createLane({
        // A 1px floor: the band hugs its frames (a button lane is button-high), not a fixed box.
        key: c.id, name: c.name, width: 1, height: 1, win, label,
        onChange: restack, onDrop() {}, stub: () => emptyStub(c.id),
      });
      row = { lane, label };
      rows.set(c.id, row);
    }
    drawLabel(row.label, c);
    return row.lane;
  }

  // A frame is kept across syncs while its file is unchanged, so the live page keeps its state.
  function frameFor(c, v) {
    const id = `variant:${v.id}`;
    const caption = captionOf(c, v);
    const chosen = v.file === c.selected_file;
    entries.set(id, { variant: v, component: c });
    const old = frames.get(id);
    if (old && old.file === v.file) {
      old.setCaption(caption, chosen);
      return old;
    }
    const f = createFrame({ id, file: v.file, caption, fit: true, live: true, sizeNote: "", onMeasured: () => measured(id) });
    f.setCaption(caption, chosen);
    f.variantId = v.id;
    frames.set(id, f);
    return f;
  }

  function sync() {
    const next = list.map(laneFor);
    const alive = new Set(list.map((c) => c.id));
    for (const [id, row] of [...rows]) {
      if (alive.has(id)) continue;
      row.lane.stop();
      rows.delete(id);
    }
    const laneSetChanged = next.length !== lanes.length || next.some((l, k) => l !== lanes[k]);
    lanes = next;
    const keep = new Set();
    list.forEach((c, k) => {
      const laneFrames = (c.variants || []).map((v) => frameFor(c, v));
      for (const f of laneFrames) keep.add(f.id);
      lanes[k].sync({ name: c.name, frames: laneFrames, saved: new Map(), na: false });
    });
    for (const id of [...frames.keys()]) {
      if (keep.has(id)) continue;
      frames.delete(id);
      entries.delete(id);
      if (unmeasured) unmeasured.delete(id);
    }
    if (laneSetChanged) canvas.overlay(lanes.map((l) => l.el));
    restack();
    canvas.setItems(lanes.flatMap((l) => l.items()));
    refitWhenMeasured();
  }

  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "No components yet"),
    h("p", {}, "Create the first one from the terminal."),
    h("code", { "data-canvas-ignore": "" }, 'drift components add --name "Button"'),
  ]);
  const canvas = createCanvas(container, {
    keymap, win, help: HELP, emptyNote, inspector, onPick,
    // Room for the lane labels that hang left of the bands.
    fitInset: 130,
    extraRects: () => lanes.map((l) => l.band()).filter((b) => b !== null),
  });

  // The component a #/components?focus=N route asks for: its sheet opens and the view fits its lane.
  const activeFocus = componentOf(focus) ? focus : null;
  if (activeFocus !== null) {
    activeId = activeFocus;
    canvas.showSheet();
  }
  sync();
  unmeasured = new Set(frames.keys());
  refitWhenMeasured();

  async function data() {
    const nextList = await api.listComponents();
    const nextLog = await loadComponentLogs(api, nextList);
    list = nextList;
    log = nextLog;
    sync();
  }

  function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
  }

  return { design, data, elements() {}, dispose() {
    for (const l of lanes) l.stop();
    canvas.dispose();
  } };
}

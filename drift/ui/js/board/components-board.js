// board/components-board.js — the Components tab: one board, no detail page. Every component is a
// lane (a band with its label hung left, like a screen type on the screens board), stacked top to
// bottom in the saved list order. A lane holds that component's variants as live frames, each sized
// to its content (frame.js fit), at their saved positions, else left to right in creation order.
// Live: hover, press, focus and typing work inside the frames. The iframe takes the pointer, so the
// handles sit outside it: a variant's caption (click selects it and opens its sheet; drag moves it
// and pushes the others, as on the screens board, and saves the positions) and a component's lane,
// band or name (click opens its sheet; drag moves the lane up or down and saves the list order). The variant
// sheet's Styles section edits the elements the variant uses (variant-styles.js); its Differences,
// States and Widths sections review it (variant-review.js). B cycles what the frames sit on: the page
// as designed, light, dark or a checkerboard.

import { h } from "/ui/js/dom.js";
import { statusMark } from "/ui/js/board/tiles.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, conditionsSection, deltaLog, entityHead, noteHandlers, notesSection, sheetSection, structureSection } from "/ui/js/board/inspector-parts.js";
import { createLane } from "/ui/js/board/lane.js";
import { LANE_GAP, stackLanes, variantCaption } from "/ui/js/board/lanes.js";
import { LANE_PAD } from "/ui/js/board/arrange.js";
import { openMenu } from "/ui/js/board/menu.js";
import { chooseVariant, saveVerdict, variantSheet, variantsSection } from "/ui/js/board/variant-sheet.js";
import { createVariantStyles, keepingParamFocus } from "/ui/js/board/variant-styles.js";
import { differences, differencesSection, loadedPage, statesSection, widthsSection } from "/ui/js/board/variant-review.js";

const HELP = [
  ["/", "Find"],
  ["F", "Fit all lanes"],
  ["1", "Actual size (selected frame, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide component details"],
  ["T", "Tidy: one row per lane"],
  ["B", "Frame background: page, light, dark, checker"],
  ["\u21e7T", "Creation order"],
  ["Esc", "Leave focus, close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click caption", "Select a variant"],
  ["Drag caption", "Move it; others are pushed"],
  ["Click lane or name", "Component details"],
  ["Drag lane or name", "Reorder components"],
  ["Dbl-click caption, double-tap", "Focus a frame"],
  ["Inside a frame", "Use the component"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

// The smallest a lane gets: the "no variant" stub's size, and the floor under a lane of tiny frames.
const LANE_FLOOR_W = 240;
const LANE_FLOOR_H = 120;
// Screen px a press on a component name travels before it drags the lane instead of clicking.
const DRAG_PX = 4;
// What the frames sit on (B): the page's own background, or one put behind the component instead.
const BG_MODES = ["page", "light", "dark", "checker"];
const BG_LABEL = { page: "Bg \u00b7 Page", light: "Bg \u00b7 Light", dark: "Bg \u00b7 Dark", checker: "Bg \u00b7 Checker" };
const BG_KEY = "drift.components.bg";
const BG_STYLE_ID = "drift-frame-bg";

// The decision log of every component, as a Map of component id -> deltas.
export async function loadComponentLogs(api, list) {
  const pairs = await Promise.all(list.map(async (c) => [c.id, await api.entityDeltas("component", c.id)]));
  return new Map(pairs);
}

// Every component's notes, as a Map of component id -> notes.
async function loadComponentNotes(api, list) {
  const pairs = await Promise.all(list.map(async (c) => [c.id, await api.listNotes("component", c.id)]));
  return new Map(pairs);
}

export function createComponentsBoard(container, { components, logs, focus = null, api, keymap, rerender, navigate, win = window }) {
  let list = components;
  let log = logs;
  let notes = new Map(); // component id -> notes
  let lanes = []; // one per component, in list order
  const rows = new Map(); // component id -> { lane, label }
  const frames = new Map(); // item id -> variant frame
  const entries = new Map(); // item id -> { variant, component }
  // The component the sheet shows when no variant is selected: the last one picked, else the first.
  let activeId = null;
  // Ids of the first sync's frames that have not reported their size yet; when the last one does,
  // the canvas fits once more (d-080). null once done.
  let unmeasured = null;
  // The lane that stays put on screen while the others stack around it: the last one a frame was
  // dragged in (as on the screens board), by key; starts as lane 0 at world y 0.
  let anchorKey;
  let anchorTop = 0;
  let dragLane = null; // the lane the current frame drag started in
  // A press on a lane: {lane, x, y, moved, dy, startTop, baseTop, order}; dy in world px,
  // order the lane order the drop would give.
  let laneDrag = null;
  // The sheet's States and Widths previews: style drafts paint into them too.
  let sheetPreviews = [];
  const styles = createVariantStyles({ api, frames: () => [...frames.values(), ...sheetPreviews], onError: (msg) => win.alert(msg) });
  let bg = BG_MODES.includes(readBg()) ? readBg() : "page";

  function readBg() {
    try {
      return win.localStorage.getItem(BG_KEY);
    } catch (_err) {
      return null;
    }
  }

  const componentOf = (id) => list.find((c) => c.id === id) || null;
  const captionOf = (c, v) => variantCaption({ ordinal: c.variants.indexOf(v) + 1, label: v.label, file: v.file });
  const logOf = (c) => log.get(c.id) || [];
  const notesOf = (c) => notes.get(c.id) || [];
  const noteWrites = (c) => noteHandlers(api, "component", c.id, win);

  function restack() {
    if (!lanes.length) return;
    const lifting = laneDrag?.moved ? laneDrag : null;
    const order = lifting ? lifting.order : lanes;
    let anchor = 0;
    let top = lifting ? lifting.baseTop : anchorTop;
    if (!lifting) {
      anchor = order.findIndex((l) => l.key === anchorKey);
      if (anchor < 0) {
        anchor = 0;
        anchorKey = order[0].key;
        top = anchorTop = order[0].top;
      }
    }
    // A band holds the pad on both sides, so the gap between bands is LANE_GAP less both pads. The
    // anchor lane stays put and the others stack around it, so a lane that grows pushes its neighbours.
    // A lifted lane follows the pointer; the others close up around the slot it would drop into.
    const tops = stackLanes(order.map((l) => l.box()), { anchor, anchorTop: top, gap: LANE_GAP - 2 * LANE_PAD });
    order.forEach((l, k) => l.place(lifting && l === lifting.lane ? lifting.startTop + lifting.dy : tops[k]));
    for (const l of lanes) for (const it of l.items()) canvas.place(it.id);
    syncTidy();
  }

  // ---- frame background (B) -----------------------------------------------------------
  function paintBg(f) {
    const doc = f.iframe?.contentDocument;
    if (!doc || !doc.head) return;
    let style = doc.getElementById(BG_STYLE_ID);
    if (!style) {
      style = doc.createElement("style");
      style.id = BG_STYLE_ID;
      doc.head.appendChild(style);
    }
    style.textContent = bg === "page" ? "" : "html, body { background: transparent !important; }";
  }

  function applyBg() {
    for (const m of BG_MODES) canvas.board.classList.toggle(`frame-bg-${m}`, m === bg);
    bgBtn.textContent = BG_LABEL[bg];
    for (const f of frames.values()) paintBg(f);
  }

  function cycleBg() {
    bg = BG_MODES[(BG_MODES.indexOf(bg) + 1) % BG_MODES.length];
    try {
      win.localStorage.setItem(BG_KEY, bg);
    } catch (_err) {
      // No storage (private mode): the choice lasts until the page goes.
    }
    applyBg();
  }

  // ---- tidy (as on the screens board) ---------------------------------------------
  const framed = () => lanes.filter((l) => l.rows().length > 0);

  // The Tidy button is there only while some lane is not yet a row.
  function syncTidy() {
    tidyBtn.hidden = lanes.every((l) => l.isRow());
  }

  // One row per lane, then the whole board glides into view.
  function glide() {
    canvas.world.classList.add("glide");
    win.setTimeout(() => canvas.world.classList.remove("glide"), 340);
    canvas.fit();
  }

  async function tidyNow() {
    const list = framed();
    if (!list.length) return;
    for (const l of list) l.tidyRow(true);
    glide();
    await Promise.all(list.map(savePositions));
  }

  async function creationOrder() {
    const list = framed();
    if (!list.length) return;
    for (const l of list) l.stop();
    try {
      await Promise.all(list.map((l) => api.clearPositions("component", l.key)));
    } catch (err) {
      win.alert(`Failed to clear positions: ${err.message}`);
      await rerender();
      return;
    }
    for (const l of list) l.tidyRow(false);
    glide();
  }

  // ---- moving: variant frames by their caption, lanes by their name -------------------
  async function savePositions(lane) {
    try {
      await api.savePositions("component", lane.key, lane.rows());
    } catch (err) {
      win.alert(`Failed to save positions: ${err.message}`);
      await rerender();
    }
  }

  const dragItems = {
    start(id) {
      const lane = lanes.find((l) => l.has(id));
      if (!lane) return;
      for (const l of lanes) if (l !== lane && l.dragging) l.finish();
      dragLane = lane;
      anchorKey = lane.key;
      anchorTop = lane.top;
      lane.dragStart(id);
    },
    move(_id, dx, dy) {
      if (dragLane) dragLane.dragMove(dx, dy);
    },
    end() {
      if (dragLane) dragLane.dragEnd();
      dragLane = null;
    },
  };

  // Where the lifted lane would drop: after every other lane whose middle is above its own.
  function liftedOrder(d) {
    const mid = (l, top) => {
      const b = l.box();
      return top + (b ? (b.y0 + b.y1) / 2 : 0);
    };
    const others = lanes.filter((l) => l !== d.lane);
    const at = others.filter((l) => mid(l, l.top) < mid(d.lane, d.startTop + d.dy)).length;
    return [...others.slice(0, at), d.lane, ...others.slice(at)];
  }

  // A press on a lane (its band or its name). The canvas never sees it (no pan). The move and the
  // release are heard on the window, and a lost capture drops the lane where it is, so the lane can
  // never stay lifted.
  function onLaneDown(e, c) {
    if (e.button !== 0 || laneDrag) return;
    const lane = rows.get(c.id)?.lane;
    if (!lane) return;
    e.stopPropagation();
    laneDrag = { lane, x: e.clientX, y: e.clientY, moved: false, dy: 0, startTop: lane.top, baseTop: lanes[0].top, order: lanes };
    const el = e.currentTarget;
    const stop = () => {
      win.removeEventListener("pointermove", onLaneMove);
      win.removeEventListener("pointerup", up);
      win.removeEventListener("pointercancel", cancel);
      el.removeEventListener("lostpointercapture", up);
    };
    const up = () => {
      stop();
      onLaneUp(componentOf(c.id) || c);
    };
    const cancel = () => {
      stop();
      onLaneCancel();
    };
    win.addEventListener("pointermove", onLaneMove);
    win.addEventListener("pointerup", up);
    win.addEventListener("pointercancel", cancel);
    el.setPointerCapture(e.pointerId);
    el.addEventListener("lostpointercapture", up);
  }

  function onLaneMove(e) {
    const d = laneDrag;
    if (!d) return;
    if (!d.moved) {
      if (Math.hypot(e.clientX - d.x, e.clientY - d.y) < DRAG_PX) return;
      d.moved = true;
      d.lane.el.classList.add("lifted");
      canvas.board.classList.add("is-dragging");
    }
    d.dy = (e.clientY - d.y) / canvas.scale();
    d.order = liftedOrder(d);
    restack();
  }

  // Lower the lifted lane, if any; returns the drag that was running.
  function dropLane() {
    const d = laneDrag;
    laneDrag = null;
    if (d?.moved) {
      d.lane.el.classList.remove("lifted");
      canvas.board.classList.remove("is-dragging");
    }
    return d;
  }

  async function onLaneUp(c) {
    const d = dropLane();
    if (!d) return;
    if (!d.moved) {
      showComponent(c.id);
      return;
    }
    const changed = d.order.some((l, k) => l !== lanes[k]);
    lanes = d.order;
    anchorKey = lanes[0].key;
    anchorTop = d.baseTop;
    restack();
    if (!changed) return;
    list = lanes.map((l) => componentOf(l.key));
    try {
      await api.saveListOrder("components", list.map((x) => x.id));
    } catch (err) {
      win.alert(`Failed to save the order: ${err.message}`);
      await rerender();
    }
  }

  function onLaneCancel() {
    if (dropLane()?.moved) restack();
  }

  // Saved positions of a component's variants, by item id.
  const savedOf = (c) => new Map((c.variants || []).map((v) => [`variant:${v.id}`, v.pos || null]));

  // A frame learnt its real size. Frames start page-wide, so until then saved positions overlap and
  // get pushed apart: lay the lane out from its saved positions again, now with the real sizes.
  function measured(id) {
    const lane = lanes.find((l) => l.has(id));
    const c = lane && componentOf(lane.key);
    if (lane && c && !lane.dragging) lane.sync({ name: c.name, frames: lane.items(), saved: savedOf(c), na: false });
    else lane?.relayout();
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

  const pageOf = (v) => loadedPage(frames.get(`variant:${v.id}`));

  function sheetForVariant(id, { variant, component }) {
    const onLoad = (p) => styles.loadedFrame(p);
    const states = statesSection(variant.file, { onLoad });
    const widths = widthsSection(variant.file, { onLoad });
    sheetPreviews = [...states.previews, ...widths.previews];
    const chosen = (component.variants || []).find((v) => v.file === component.selected_file);
    const diff = chosen && chosen !== variant
      ? differencesSection(captionOf(component, chosen), differences(pageOf(chosen), pageOf(variant)))
      : null;
    const usedIn = component.used_in || [];
    const tryIn = usedIn.length
      ? sheetSection(`Try in · ${usedIn.length}`, ...usedIn.map((screen) => h("a", {
        class: "sheet-chip", target: "_blank", rel: "noopener",
        href: screen.files && screen.files.length
          ? `/design/${encodeURIComponent(screen.files[0])}?use=${encodeURIComponent(variant.file)}`
          : `/screen/${screen.id}?use=${encodeURIComponent(variant.file)}`,
      }, screen.name)))
      : null;
    return variantSheet({
      variant, caption: captionOf(component, variant), chosen: variant.file === component.selected_file,
      onSelect: () => chooseVariant(api, variant, { win, rerender }),
      locked: component.status === "finalised",
      onVerdict: (outcome, note) => saveVerdict(api, variant, outcome, note, { win, rerender }),
      sections: [styles.section(frames.get(id)), tryIn, diff, states.el, widths.el,
        notesSection(notesOf(component).filter((n) => n.variant_id === variant.id), logOf(component).filter((d) => d.variant_id === variant.id),
          { variantId: variant.id, ...noteWrites(component) }),
        deltaLog(logOf(component))],
    });
  }

  // Rebuild the sheet, keeping a Styles input that is being typed in.
  const refreshSheet = () => keepingParamFocus(container, () => canvas.refreshInspector());

  function sheetForComponent(c) {
    const onMore = (anchor) => openMenu({ anchor, keymap, win, items: entityActions("component", c, { api, win, navigate, onBoard: true }) });
    const variantRows = (c.variants || []).length
      ? variantsSection({
        variants: c.variants, caption: (v) => captionOf(c, v), selectedFile: c.selected_file, meta: () => null,
        onPick: (v) => pickVariant(c, `variant:${v.id}`),
      })
      : null;
    return { ...entityHead(c, { onMore }), sections: [aboutSection(c), conditionsSection(c), variantRows, structureSection(c), notesSection(notesOf(c), logOf(c), noteWrites(c)), deltaLog(logOf(c))] };
  }

  function inspector(selId) {
    sheetPreviews = [];
    const entry = entries.get(selId);
    if (entry) return sheetForVariant(selId, entry);
    const c = componentOf(activeId) || list[0];
    return c ? sheetForComponent(c) : { title: "Components", sections: [] };
  }

  // ---- lanes and frames ---------------------------------------------------------
  function drawLabel(label, c) {
    const count = (c.variants || []).length;
    label.replaceChildren(
      h("b", { class: "board-lane-name" }, c.name), " ",
      statusMark(c.status), " ",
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
        onkeydown: (e) => { if (e.key === "Enter") showComponent(c.id); },
      });
      const lane = createLane({
        // A 1px floor: the band hugs its frames (a button lane is button-high), not a fixed box.
        key: c.id, name: c.name, width: 1, height: 1, win, label,
        onChange: restack, onDrop: savePositions, stub: () => emptyStub(c.id),
      });
      // The whole lane is the component's handle: drag moves it up or down, a click opens its sheet.
      lane.el.classList.add("lane-grab");
      lane.el.addEventListener("pointerdown", (e) => onLaneDown(e, c));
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
      old.setCaption(caption, chosen, v.verdict);
      return old;
    }
    const f = createFrame({ id, file: v.file, caption, fit: true, live: true, sizeNote: "", onMeasured: () => measured(id) });
    f.setCaption(caption, chosen, v.verdict);
    f.variantId = v.id;
    // After frame.js measured the page: paint the style drafts into it, and list its elements.
    f.iframe.addEventListener("load", () => {
      paintBg(f);
      styles.loadedFrame(f);
      // The selected variant's sheet lists this page's elements, or compares against it.
      if (entries.get(canvas.selectedId())?.component.id === c.id) refreshSheet();
    });
    frames.set(id, f);
    return f;
  }

  function sync() {
    if (dropLane()?.moved) restack(); // the list changed under a lifted lane: it drops back unsaved
    const next = list.map(laneFor);
    const alive = new Set(list.map((c) => c.id));
    for (const [id, row] of [...rows]) {
      if (alive.has(id)) continue;
      row.lane.stop();
      if (dragLane === row.lane) dragLane = null;
      rows.delete(id);
    }
    const laneSetChanged = next.length !== lanes.length || next.some((l, k) => l !== lanes[k]);
    lanes = next;
    const keep = new Set();
    list.forEach((c, k) => {
      const laneFrames = (c.variants || []).map((v) => frameFor(c, v));
      for (const f of laneFrames) keep.add(f.id);
      lanes[k].sync({ name: c.name, frames: laneFrames, saved: savedOf(c), na: false });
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
  const bgBtn = h("button", { class: "zoom-btn", "data-tip": "Frame background", "data-key": "B", "data-tip-place": "above", "aria-label": "Frame background", onclick: cycleBg }, BG_LABEL[bg]);
  const tidyBtn = h("button", { class: "zoom-btn", "data-tip": "Tidy", "data-key": "T", "data-tip-place": "above", "aria-label": "Tidy", onclick: tidyNow }, "Tidy");
  const canvas = createCanvas(container, {
    keymap, win, help: HELP, emptyNote, inspector, onPick, dragItems, pillExtras: [tidyBtn, bgBtn],
    // Room for the lane labels that hang left of the bands.
    fitInset: 130,
    extraRects: () => lanes.map((l) => l.band()).filter((b) => b !== null),
  });
  const unbindKeys = keymap.bind({ t: tidyNow, "Shift+t": creationOrder, b: cycleBg }, "board");
  applyBg();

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
    const [nextLog, nextNotes] = await Promise.all([loadComponentLogs(api, nextList), loadComponentNotes(api, nextList)]);
    list = nextList;
    log = nextLog;
    notes = nextNotes;
    keepingParamFocus(container, sync);
  }

  async function elements() {
    await styles.refresh();
    refreshSheet();
  }
  elements().catch((err) => win.alert(`Failed to load elements: ${err.message}`));
  loadComponentNotes(api, list).then((loaded) => { notes = loaded; refreshSheet(); })
    .catch((err) => win.alert(`Failed to load notes: ${err.message}`));

  function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
    // The sheet's previews are separate pages of the selected file: build them again.
    const entry = entries.get(canvas.selectedId());
    if (entry && files.includes(entry.variant.file)) refreshSheet();
  }

  return { design, data, elements, dispose() {
    for (const l of lanes) l.finish(); // a drop is saved even if the view goes mid-glide
    for (const l of lanes) l.stop();
    unbindKeys();
    canvas.dispose();
  } };
}

// board/board.js — the variant board: one implicit desktop row of inert frames
// on the generic canvas, plus an inspector card. Live reload patches the frames
// in place and never reloads the page (d-045).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { deltaLog, entitySection } from "/ui/js/board/inspector-parts.js";
import { laneBounds, orderByX, placeAfter, push, resolve, tidy } from "/ui/js/board/arrange.js";
import { FRAME_W } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";

const HELP = [
  ["F", "Fit all frames"],
  ["1", "Actual size (selected frame, or centre)"],
  ["Esc", "Leave frame, deselect, then fit"],
  ["Click", "Select a frame"],
  ["Double-click", "Focus a frame and interact"],
  ["Drag frame", "Move it; others are pushed"],
  ["T", "Tidy into one row"],
  ["Shift+T", "Creation order"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll", "Zoom at the pointer"],
];

const frameLabel = (v) => v.label || v.file;

export function createBoard(container, { entityType, entity, deltas, api, keymap, rerender, navigate, win = window }) {
  let current = entity;
  let log = deltas;
  let order = []; // frames in variant order
  const frames = new Map(); // item id -> frame
  const variants = new Map(); // item id -> variant
  let rects = [];
  const pos = new Map(); // item id -> {x, y}, lane-relative world px
  let dragging = null; // {base: Rect[]} while a frame is being dragged
  let lane = null;
  const laneEl = h("div", { class: "board-lane" });

  function drawLane() {
    laneEl.hidden = !lane;
    if (!lane) return;
    Object.assign(laneEl.style, {
      left: `${lane.x0}px`, top: `${lane.y0}px`, width: `${lane.x1 - lane.x0}px`, height: `${lane.y1 - lane.y0}px`,
    });
  }

  // Adopt rects as the layout (unsaved); `grow` keeps the lane from shrinking mid-drag.
  function apply(next, grow = false) {
    rects = next;
    order.forEach((f, i) => {
      pos.set(f.id, { x: next[i].x0, y: next[i].y0 });
      f.rect = () => rects[i];
    });
    lane = laneBounds(rects, lane, { dragging: grow });
    drawLane();
  }

  // Saved or kept positions where known, else after the rightmost frame; then
  // frames that grew are pushed apart. Never saved.
  function layout() {
    const acc = [];
    for (const f of order) {
      const p = pos.get(f.id);
      acc.push(p ? { x0: p.x, y0: p.y, x1: p.x + FRAME_W, y1: p.y + f.height } : placeAfter(acc, f.height));
    }
    apply(resolve(acc));
  }

  function relayout() {
    layout();
    for (const f of order) canvas.place(f.id);
  }

  function placeAll() {
    for (const f of order) canvas.place(f.id);
  }

  async function savePositions() {
    const rows = order.map((f, i) => ({ variant_id: variants.get(f.id).id, x: rects[i].x0, y: rects[i].y0 }));
    try {
      await api.savePositions(entityType, entity.id, rows);
    } catch (err) {
      win.alert(`Failed to save positions: ${err.message}`);
      await rerender();
    }
  }

  const dragItems = {
    start() {
      dragging = { base: rects.map((r) => ({ ...r })) };
    },
    move(id, dx, dy) {
      const i = order.findIndex((f) => f.id === id);
      const b = dragging.base[i];
      apply(push(dragging.base, i, { x: b.x0 + dx, y: b.y0 + dy }), true);
      placeAll();
    },
    async end() {
      dragging = null;
      lane = laneBounds(rects);
      drawLane();
      await savePositions();
    },
  };

  async function tidyNow() {
    if (!order.length) return;
    lane = null;
    apply(tidy(rects, orderByX(rects)));
    placeAll();
    await savePositions();
  }

  async function creationOrder() {
    if (!order.length) return;
    try {
      await api.clearPositions(entityType, entity.id);
    } catch (err) {
      win.alert(`Failed to clear positions: ${err.message}`);
      await rerender();
      return;
    }
    lane = null;
    apply(tidy(rects, order.map((_, i) => i)));
    placeAll();
  }

  async function selectVariant(variant) {
    try {
      await api.selectVariant(entityType, variant.id);
      // Success broadcasts an SSE "reload"; data() below patches the board in place.
    } catch (err) {
      win.alert(`Failed to select variant: ${err.message}`);
      await rerender();
    }
  }

  function onMore(anchor) {
    openMenu({ anchor, keymap, win, items: entityActions(entityType, current, { api, win, navigate, onBoard: true }) });
  }

  function variantSection(v) {
    const isSelected = v.file === current.selected_file;
    return h("div", { class: "inspector-section" }, [
      h("div", { class: "inspector-title" }, frameLabel(v)),
      h("div", { class: "card-meta" }, [
        isSelected ? h("span", { class: "badge status-approved" }, "selected") : h("span", { class: "badge" }, v.file),
      ]),
      v.rationale ? h("div", { class: "card-meta" }, v.rationale) : null,
      h("div", { class: "card-actions" }, [
        isSelected ? null : h("button", { class: "btn", onclick: () => selectVariant(v) }, "Select this variant"),
        h("button", { class: "btn", onclick: () => win.open(`/design/${v.file}`, "_blank", "noopener") }, "Open"),
      ]),
    ]);
  }

  function inspector(selId) {
    const v = variants.get(selId);
    return [v ? variantSection(v) : entitySection(current, { onMore }), deltaLog(log)];
  }

  const tidyBtn = h("button", { class: "zoom-btn", title: "Tidy (T)", "aria-label": "Tidy (T)", onclick: tidyNow }, "Tidy");
  const canvas = createCanvas(container, {
    keymap, win, help: HELP, emptyNote: "No variants yet.", inspector, dragItems, pillExtras: [tidyBtn],
  });
  canvas.overlay([laneEl]);
  const unbindKeys = keymap.bind({ t: tidyNow, "Shift+t": creationOrder }, "board");

  function frameFor(v) {
    const id = `variant:${v.id}`;
    variants.set(id, v);
    const old = frames.get(id);
    if (old) {
      old.cap.textContent = frameLabel(v);
      return old;
    }
    const f = createFrame({ id, file: v.file, caption: frameLabel(v), onMeasured: relayout });
    frames.set(id, f);
    return f;
  }

  function sync(list) {
    const ids = new Set(list.map((v) => `variant:${v.id}`));
    for (const id of [...frames.keys()]) {
      if (ids.has(id)) continue;
      frames.delete(id);
      variants.delete(id);
    }
    order = list.map(frameFor);
    for (const id of [...pos.keys()]) if (!ids.has(id)) pos.delete(id);
    for (const v of list) {
      const id = `variant:${v.id}`;
      if (dragging && pos.has(id)) continue; // an SSE refresh mid-drag must not snap back
      if (v.pos) pos.set(id, { x: v.pos.x, y: v.pos.y });
      else pos.delete(id);
    }
    layout();
    canvas.setItems(order);
  }

  sync(current.variants || []);

  async function data() {
    const [next, nextLog] = await Promise.all([api.getEntity(entityType, entity.id), api.entityDeltas(entityType, entity.id)]);
    if (!next) return;
    current = next;
    log = nextLog;
    sync(next.variants || []);
  }

  function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
  }

  return { design, data, elements() {}, dispose() { unbindKeys(); canvas.dispose(); } };
}

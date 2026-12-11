// board/board.js — the variant board: one implicit desktop row of inert frames
// on the generic canvas, plus an inspector card. Live reload patches the frames
// in place and never reloads the page (d-045).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { deltaLog, entitySection } from "/ui/js/board/inspector-parts.js";
import { rowLayout } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";

const HELP = [
  ["F", "Fit all frames"],
  ["1", "Actual size (selected frame, or centre)"],
  ["Esc", "Leave frame, deselect, then fit"],
  ["Click", "Select a frame"],
  ["Double-click", "Focus a frame and interact"],
  ["Drag", "Pan the canvas"],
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

  function layout() {
    rects = rowLayout(order.map((f) => f.height));
    order.forEach((f, i) => { f.rect = () => rects[i]; });
  }

  function relayout() {
    layout();
    for (const f of order) canvas.place(f.id);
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

  const canvas = createCanvas(container, { keymap, win, help: HELP, emptyNote: "No variants yet.", inspector });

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

  return { design, data, elements() {}, dispose: canvas.dispose };
}

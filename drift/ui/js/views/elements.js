// views/elements.js — #/elements (every element as a tile, grouped by kind) and
// #/element?key= (the element's board: one frame per design file using it, plus
// the inspector with the editable params).
//
// Typing a param sets its custom property on every [data-drift] node in every
// frame (zero network cost); committing (change) sends one PATCH.

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { elementSample } from "/ui/js/board/element-sample.js";
import { createFrame } from "/ui/js/board/frame.js";
import { columnsLayout, rowLayout } from "/ui/js/board/layout.js";
import { createTile } from "/ui/js/board/tiles.js";
import { elementKind, KIND_LABEL, KINDS } from "/ui/js/elements-model.js";

const LIST_HELP = [
  ["/", "Find"],
  ["F", "Fit all tiles"],
  ["- =", "Zoom out / in"],
  ["Esc", "Close help, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Open the element's board"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

const DETAIL_HELP = [
  ["/", "Find"],
  ["S", "Switch board"],
  ["[ ]", "Previous / next board"],
  ["\u232b", "Back to the list"],
  ["F", "Fit all frames"],
  ["1", "Actual size (selected frame, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide board details"],
  ["\u21b5", "Open selected in new tab"],
  ["Esc", "Leave focus, close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Select a frame"],
  ["Dbl-click, double-tap", "Focus a frame"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

const TILE = { w: 240, h: 120, colGap: 40, rowGap: 70 };
const byId = (a, b) => a.id - b.id;

const metaOf = (el) => Object.values(el.params).join(" · ") || "no params";
const tileFields = (el) => ({ title: el.key, status: el.state, needsReview: false, meta: metaOf(el) });
const tileData = (el, kind) => ({ kind, state: el.state });

export async function elementsListView(container, { api, keymap, navigate }) {
  container.classList.add("main-board");
  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "No elements yet"),
    h("p", {}, "Tag markup with data-drift=\"role/variant\" or add one from the terminal."),
    h("code", { "data-canvas-ignore": "" }, "drift elements add --role button --variant primary"),
  ]);
  const canvas = createCanvas(container, {
    keymap, help: LIST_HELP, emptyNote, inspector: null,
    onPick: (id) => navigate("element", { key: id.slice("element:".length) }),
  });
  const tiles = new Map(); // item id -> { tile, sig }

  function tileFor(el, kind, rect) {
    const id = `element:${el.key}`;
    const sig = JSON.stringify([el.params, kind, el.state]);
    let rec = tiles.get(id);
    if (!rec) {
      const tile = createTile({ id, ...tileFields(el), thumb: elementSample(el, kind), data: tileData(el, kind) });
      rec = { tile, sig };
      tiles.set(id, rec);
    } else if (rec.sig !== sig) {
      rec.sig = sig;
      rec.tile.update(tileFields(el));
      rec.tile.el.querySelector(".tile-shot").replaceChildren(elementSample(el, kind));
      Object.assign(rec.tile.el.dataset, tileData(el, kind));
    }
    rec.tile.rect = () => rect;
    return rec.tile;
  }

  function show(list) {
    const groups = KINDS.map((kind) => ({
      kind,
      list: list.map((el) => ({ el, kind: elementKind(el) })).filter((e) => e.kind === kind)
        .sort((a, b) => (a.el.key < b.el.key ? -1 : a.el.key > b.el.key ? 1 : 0)),
    })).filter((g) => g.list.length);
    const rects = columnsLayout(groups.map((g) => g.list.length), TILE);
    const items = groups.flatMap((g, c) => g.list.map((e, r) => tileFor(e.el, g.kind, rects[c][r])));
    const ids = new Set(items.map((t) => t.id));
    for (const id of [...tiles.keys()]) if (!ids.has(id)) tiles.delete(id);
    canvas.setItems(items);
    canvas.overlay(groups.map((g, c) => {
      const head = h("div", { class: "kind-head" }, KIND_LABEL[g.kind]);
      head.style.left = `${c * (TILE.w + TILE.colGap)}px`;
      return head;
    }));
  }

  const refresh = async () => show(await api.listElements());
  await refresh();
  return { data: refresh, elements: refresh, dispose: canvas.dispose };
}

export async function elementDetailView(container, { api, params, keymap, rerender, navigate, win = window }) {
  container.classList.add("main-board");
  const key = params.key;
  const list = await api.listElements();
  const found = list.find((e) => e.key === key);
  if (!found) {
    container.appendChild(h("div", { class: "empty-state" }, `Element "${key}" not found.`));
    return;
  }
  const id = found.id;
  const load = async () => {
    const [element, usage] = await Promise.all([api.getElement(id), api.elementUsage(id)]);
    return { element, usage };
  };
  let { element, usage } = await load();

  const frames = new Map(); // file -> frame
  let order = [];
  let rects = [];
  let swatch = null;

  function layout() {
    rects = rowLayout(order.map((f) => f.height));
    order.forEach((f, i) => { f.rect = () => rects[i]; });
  }

  function relayout() {
    layout();
    for (const f of order) canvas.place(f.id);
  }

  // Every [data-drift] node of this element in every frame (CSS.escape: keys carry "/").
  function livePreview(name, value) {
    swatch.style.setProperty(`--${name}`, value);
    for (const f of frames.values()) {
      const d = f.iframe?.contentDocument;
      if (!d) continue;
      for (const node of d.querySelectorAll(`[data-drift="${CSS.escape(element.key)}"]`)) node.style.setProperty(`--${name}`, value);
    }
  }

  async function commit(name, value) {
    try {
      await api.patchElementParams(id, { [name]: value });
    } catch (err) {
      livePreview(name, element.params[name] || "");
      win.alert(`Failed to save ${name}: ${err.message}`);
      await rerender();
    }
  }

  async function approve() {
    try {
      await api.approveElement(id, { scope: "element" });
    } catch (err) {
      win.alert(`Failed to approve: ${err.message}`);
      await rerender();
    }
  }

  function paramRow(name, diffRow) {
    const drifted = Boolean(diffRow && diffRow.drifted);
    const preferred = diffRow && diffRow.preferred != null
      ? `preferred: ${diffRow.preferred} (${diffRow.scope})${drifted ? " · drifted" : ""}`
      : "no preferred value yet";
    return h("div", { class: `param-row${drifted ? " drift" : ""}` }, [
      h("span", { class: "name" }, name),
      h("input", {
        value: element.params[name] ?? "", "data-param": name,
        oninput: (e) => livePreview(name, e.target.value),
        onchange: (e) => commit(name, e.target.value),
      }),
      h("span", { class: "preferred" }, preferred),
    ]);
  }

  function inspector() {
    const kind = elementKind(element);
    const diff = Object.fromEntries((element.diff || []).map((r) => [r.param, r]));
    const names = [...new Set([...Object.keys(element.params), ...Object.keys(diff)])];
    swatch = elementSample(element, kind);
    const files = new Set(usage.map((u) => u.file)).size;
    const section = h("div", { class: "inspector-section" }, [
      h("div", { class: "section-title" }, "Element"),
      h("div", { class: "card-meta" }, `Used in ${files} file${files === 1 ? "" : "s"} · edits show on every frame`),
      swatch,
      ...names.map((n) => paramRow(n, diff[n])),
      h("div", { class: "card-actions" }, h("button", { class: "btn primary", "data-action": "approve", onclick: approve }, "Approve current values")),
    ]);
    return { title: element.key, chips: [h("span", { class: "sheet-chip" }, element.state)], sections: [section] };
  }

  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "Not used in any design file yet."),
    h("code", { "data-canvas-ignore": "" }, `data-drift="${key}"`),
  ]);
  const canvas = createCanvas(container, { keymap, win, help: DETAIL_HELP, emptyNote, inspector, onExit: () => navigate("elements"),
    onOpen: (id) => win.open(`/design/${id.slice("file:".length)}`, "_blank", "noopener"),
  });

  const captionOf = (file) => {
    const hosts = usage.filter((u) => u.file === file).map((u) => `${u.host_type} #${u.host_id}`);
    return `${file} — ${hosts.join(", ")}`;
  };

  function sync() {
    const files = [...new Set(usage.map((u) => u.file))];
    for (const file of [...frames.keys()]) if (!files.includes(file)) frames.delete(file);
    order = files.map((file) => {
      let f = frames.get(file);
      if (f) {
        f.cap.textContent = captionOf(file);
      } else {
        f = createFrame({ id: `file:${file}`, file, caption: captionOf(file), onMeasured: relayout });
        f.iframe.dataset.usageKey = file;
        frames.set(file, f);
      }
      return f;
    });
    layout();
    canvas.setItems(order);
  }

  // setItems refreshes the inspector; keep the focused param input and its caret.
  function refreshKeepingFocus() {
    const active = container.ownerDocument.activeElement;
    const name = active?.dataset?.param;
    const caret = name ? [active.selectionStart, active.selectionEnd] : null;
    sync();
    if (!name) return;
    const input = container.querySelector(`.param-row input[data-param="${CSS.escape(name)}"]`);
    if (!input) return;
    input.focus();
    try { input.setSelectionRange(...caret); } catch (_err) { /* not a text input */ }
  }

  sync();

  async function data() {
    ({ element, usage } = await load());
    refreshKeepingFocus();
  }

  return {
    data, elements: data,
    design(files) { for (const f of frames.values()) if (files.includes(f.file)) f.reload(); },
    dispose: canvas.dispose,
  };
}

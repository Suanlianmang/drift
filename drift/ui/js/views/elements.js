// views/elements.js — #/elements: every element as a tile, grouped by kind, on one board. A click
// selects a tile and opens the side sheet right there: the editable params, the preferred values,
// and where the element is used. #/elements?key=K opens K's sheet; #/element?key=K redirects here.
//
// Typing a param repaints the element's sample (tile and sheet) from the typed values, with no
// network cost; committing (change) sends one PATCH.

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { elementSample } from "/ui/js/board/element-sample.js";
import { factList, sheetSection } from "/ui/js/board/inspector-parts.js";
import { columnsLayout } from "/ui/js/board/layout.js";
import { createTile } from "/ui/js/board/tiles.js";
import { elementKind, KIND_LABEL, KINDS } from "/ui/js/elements-model.js";

const LIST_HELP = [
  ["/", "Find"],
  ["F", "Fit all tiles"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide element details"],
  ["Esc", "Close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Select; edit in the side sheet"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

const TILE = { w: 240, h: 120, colGap: 40, rowGap: 70 };

const metaOf = (el) => Object.values(el.params).join(" · ") || "no params";
const tileFields = (el) => ({ title: el.key, status: el.state, needsReview: false, meta: metaOf(el) });
const tileData = (el, kind) => ({ kind, state: el.state });

const hostHash = {
  screen: (id) => `#/screen?id=${id}`,
  component: (id) => `#/components?focus=${id}`,
  flow: (id) => `#/flow?id=${id}`,
};

// "Used in": one row per design file, a link to each screen, component or flow that holds it.
function usedInSection(usage) {
  const hostsByFile = new Map();
  for (const u of usage) hostsByFile.set(u.file, [...(hostsByFile.get(u.file) || []), u]);
  if (!hostsByFile.size) return sheetSection("Used in", h("div", { class: "card-meta" }, "Not used in any design file yet."));
  const rows = [...hostsByFile].map(([file, hosts]) => [
    file,
    h("span", {}, hosts.map((u) => h("a", { class: "sheet-chip", href: hostHash[u.host_type]?.(u.host_id) ?? "#/elements" }, `${u.host_type} #${u.host_id}`))),
  ]);
  return sheetSection(`Used in · ${hostsByFile.size}`, factList(rows));
}

export async function elementsListView(container, { api, params, keymap, rerender, win = window }) {
  container.classList.add("main-board");
  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "No elements yet"),
    h("p", {}, "Tag markup with data-drift=\"role/variant\" or add one from the terminal."),
    h("code", { "data-canvas-ignore": "" }, "drift elements add --role button --variant primary"),
  ]);
  const tiles = new Map(); // item id -> { tile, sig }
  let list = [];
  // The selected (or last selected) element in full: {key, id, element, usage}; `draft` holds its params as typed.
  let detail = null;
  let draft = {};
  let swatch = null; // the sheet's sample of the draft

  // ---- side sheet ----------------------------------------------------------------
  async function loadDetail(key) {
    const found = list.find((e) => e.key === key);
    if (!found) return false;
    const [element, usage] = await Promise.all([api.getElement(found.id), api.elementUsage(found.id)]);
    detail = { key, id: found.id, element, usage };
    draft = { ...element.params };
    return true;
  }

  // The tile's sample and its meta line follow the draft; the kind stays the saved one so the tile keeps its column.
  function paintTile() {
    const rec = tiles.get(`element:${detail.key}`);
    if (!rec) return;
    const view = { ...detail.element, params: draft };
    rec.tile.update(tileFields(view));
    rec.tile.el.querySelector(".tile-shot").replaceChildren(elementSample(view, elementKind(detail.element)));
  }

  function livePreview(name, value) {
    draft[name] = value;
    const next = elementSample({ ...detail.element, params: draft }, elementKind(detail.element));
    swatch.replaceWith(next);
    swatch = next;
    paintTile();
  }

  async function commit(name, value) {
    try {
      await api.patchElementParams(detail.id, { [name]: value });
    } catch (err) {
      livePreview(name, detail.element.params[name] || "");
      win.alert(`Failed to save ${name}: ${err.message}`);
      await rerender();
    }
  }

  async function approve() {
    try {
      await api.approveElement(detail.id, { scope: "element" });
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
        value: draft[name] ?? "", "data-param": name,
        oninput: (e) => livePreview(name, e.target.value),
        onchange: (e) => commit(name, e.target.value),
      }),
      h("span", { class: "preferred" }, preferred),
    ]);
  }

  function sheetForElement({ element, usage }) {
    const diff = Object.fromEntries((element.diff || []).map((r) => [r.param, r]));
    const names = [...new Set([...Object.keys(draft), ...Object.keys(diff)])];
    swatch = elementSample({ ...element, params: draft }, elementKind(element));
    const section = h("div", { class: "inspector-section" }, [
      h("div", { class: "section-title" }, "Element"),
      swatch,
      ...names.map((n) => paramRow(n, diff[n])),
      h("div", { class: "card-actions" }, h("button", { class: "btn primary", "data-action": "approve", onclick: approve }, "Approve current values")),
    ]);
    return { title: element.key, chips: [h("span", { class: "sheet-chip" }, element.state)], sections: [section, usedInSection(usage)] };
  }

  // selId is an element tile, or null (I / the nav: the last selected element).
  function inspector(selId) {
    const key = selId ? selId.slice("element:".length) : detail?.key;
    if (detail && key === detail.key) return sheetForElement(detail);
    return { title: "Elements", sections: [sheetSection("Element", h("div", { class: "card-meta" }, "Click an element to edit its params."))] };
  }

  async function pick(key) {
    try {
      if (!(await loadDetail(key))) return;
    } catch (err) {
      win.alert(`Failed to load ${key}: ${err.message}`);
      return;
    }
    canvas.select(`element:${key}`);
    canvas.showSheet();
  }

  const canvas = createCanvas(container, {
    keymap, win, help: LIST_HELP, emptyNote, inspector,
    onPick: (id) => pick(id.slice("element:".length)),
  });

  // ---- tiles ------------------------------------------------------------------------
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

  function show(elements) {
    const groups = KINDS.map((kind) => ({
      kind,
      list: elements.map((el) => ({ el, kind: elementKind(el) })).filter((e) => e.kind === kind)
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

  // setItems rebuilds the sheet; keep the focused param input and its caret.
  function showKeepingFocus(elements) {
    const active = container.ownerDocument.activeElement;
    const name = active?.dataset?.param;
    const caret = name ? [active.selectionStart, active.selectionEnd] : null;
    show(elements);
    if (!name) return;
    const input = container.querySelector(`.param-row input[data-param="${CSS.escape(name)}"]`);
    if (!input) return;
    input.focus();
    try { input.setSelectionRange(...caret); } catch (_err) { /* not a text input */ }
  }

  async function refresh() {
    list = await api.listElements();
    if (detail) {
      const key = detail.key;
      detail = null;
      try {
        await loadDetail(key); // false when the element is gone: the sheet falls back to its note
      } catch (err) {
        win.alert(`Failed to load ${key}: ${err.message}`);
      }
    }
    showKeepingFocus(list);
    if (detail) paintTile(); // an unsaved draft gave way to the saved values: the tile follows
  }

  list = await api.listElements();
  show(list);
  if (params.key) await pick(params.key);
  return { data: refresh, elements: refresh, dispose: canvas.dispose };
}

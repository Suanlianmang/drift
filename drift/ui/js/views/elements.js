// views/elements.js — #/elements: every element as a tile, grouped by kind, on one board.
//
// A click selects a tile and opens the side sheet right there: the element's values (edit, add,
// add behind "+ Value", approve all or one at a chosen scope from the Approve menu, undo an approval;
// Fork, Remove a value and Delete in ⋯), where it is
// used (each host by name, and live previews of the files) and its value history. With nothing
// selected (I, or the nav), the sheet shows the defaults every element inherits (role and global
// approvals) and a form for a new element. The pill filters the tiles: all, drifted, proposed,
// unused. #/elements?key=K opens K's sheet; #/element?key=K redirects here.
//
// Typing a value repaints the element's sample (tile and sheet) and its previews from the typed
// values, with no network cost; committing (change) sends one PATCH. Every write is followed by the
// server's "elements" event, which refreshes the board.

import { h } from "/ui/js/dom.js";
import { chevronDownIcon, dotsIcon } from "/ui/js/icons.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { elementSample, printsParams } from "/ui/js/board/element-sample.js";
import { factList, sheetSection } from "/ui/js/board/inspector-parts.js";
import { columnsLayout } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";
import { createTile, statusMark } from "/ui/js/board/tiles.js";
import { preview } from "/ui/js/board/variant-review.js";
import { elementKind, KIND_LABEL, KINDS } from "/ui/js/elements-model.js";

const LIST_HELP = [
  ["/", "Find"],
  ["F", "Fit all tiles"],
  ["1", "Actual size (selected tile, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Defaults and new element"],
  ["Esc", "Close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Select; edit in the side sheet"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];

// rowGap fits the meta line plus the next caption down to ~62% zoom; below that the meta fades out (.tile-meta).
const TILE = { w: 240, h: 120, colGap: 40, rowGap: 96 };
// Live previews of the files that use the element, at most this many.
const MAX_PREVIEWS = 6;
const SHEET_W = 372;
const HISTORY_ROWS = 12;

const FILTERS = [
  ["all", "All", () => true],
  ["drifted", "Drifted", (el) => el.state === "drifted"],
  ["proposed", "Proposed", (el) => el.state === "proposed"],
  ["unused", "Unused", (el) => !(el.usage || []).length],
];

const SCOPES = [["element", "This element"], ["role", "Its role"], ["global", "Global"]];

// The meta line lists the values unless the sample above it already prints them.
const metaOf = (el, kind) => {
  const values = printsParams(el, kind) ? "" : Object.values(el.params).join(" · ") || "no params";
  const unused = !(el.usage || []).length;
  return [unused ? "unused" : "", values].filter(Boolean).join(" · ");
};
const tileFields = (el, kind) => ({ title: el.key, status: el.state, needsReview: false, meta: metaOf(el, kind) });
const tileData = (el, kind) => ({ kind, state: el.state });

const hostHash = {
  screen: (id) => `#/screen?id=${id}`,
  component: (id) => `#/components?focus=${id}`,
  flow: (id) => `#/flow?id=${id}`,
};

// History and defaults are extras: one failing (an older server without the route) leaves them empty
// instead of blanking the whole board.
const optional = (promise) => promise.catch(() => []);

const cssString = (value) => value.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/[\n\r]/g, "");

// "Used in": one row per host (its name, a link to its board) with the files it uses the element in,
// then live previews of those files.
function usedInSection(usage, previews) {
  if (!usage.length) return sheetSection("Used in", h("div", { class: "card-meta" }, "Not used in any design file yet."));
  const byHost = new Map();
  for (const u of usage) {
    const k = `${u.host_type}:${u.host_id}`;
    byHost.set(k, [...(byHost.get(k) || []), u]);
  }
  const rows = [...byHost.values()].map((list) => {
    const u = list[0];
    const name = u.host_name || `${u.host_type} #${u.host_id}`;
    return [
      h("a", { class: "sheet-chip", href: hostHash[u.host_type]?.(u.host_id) ?? "#/elements" }, name),
      h("span", { class: "card-meta" }, `${u.host_type} \u00b7 ${list.map((x) => x.file).join(", ")}`),
    ];
  });
  return sheetSection(
    `Used in \u00b7 ${byHost.size}`,
    h("div", { class: "used-rows" }, rows.flat()),
    previews.length ? h("div", { class: "pv-stack" }, previews.map((p) => p.el)) : null,
  );
}

function historySection(history) {
  if (!history.length) return null;
  const rows = history.slice(0, HISTORY_ROWS).map((r) => h("div", { class: "delta-row" }, [
    h("span", { class: "delta-time" }, r.created_at.slice(5, 16).replace("T", " ")),
    h("span", {}, [h("b", {}, r.name), ` ${r.value}`, h("span", { class: "card-meta" }, ` \u00b7 ${r.source}`)]),
  ]));
  return sheetSection(`History \u00b7 ${history.length}`, h("div", { class: "delta-list" }, rows));
}

// Rebuild the sheet without losing the input being typed in (and its caret).
function keepingFocus(root, rebuild) {
  const active = root.ownerDocument.activeElement;
  const id = active?.dataset?.focus;
  const caret = id ? [active.selectionStart, active.selectionEnd] : null;
  rebuild();
  if (!id) return;
  const input = root.querySelector(`[data-focus="${CSS.escape(id)}"]`);
  if (!input) return;
  input.focus();
  try { input.setSelectionRange(...caret); } catch (_err) { /* not a text input */ }
}

export async function elementsListView(container, { api, params, keymap, rerender, win = window }) {
  container.classList.add("main-board");
  const emptyNote = h("div", { class: "board-empty-hint" }, [
    h("h2", {}, "No elements yet"),
    h("p", {}, "Tag markup with data-drift=\"role/variant\", or press I to add one."),
    h("code", { "data-canvas-ignore": "" }, "drift elements add --role button --variant primary"),
  ]);
  const tiles = new Map(); // item id -> { tile, sig }
  let list = [];
  let prefs = [];
  let filter = "all";
  let adding = false; // the add-a-value inputs are open
  // The selected (or last selected) element in full: {key, id, element, usage, history}; `draft` holds its params as typed.
  let detail = null;
  let draft = {};
  let swatch = null; // the sheet's sample of the draft
  let previews = []; // live previews of the files that use the selected element
  let forking = false; // the Fork form is open
  let shownKey = null; // the element the Fork form belongs to
  let wanted = null; // the key the user last picked: what a refresh reloads
  let loads = 0; // loadDetail calls so far: only the newest one lands

  const fail = async (what, err) => {
    win.alert(`${what}: ${err.message}`);
    await rerender();
  };

  // ---- side sheet: the selected element ------------------------------------------------
  // Load an element in full. A refresh and a pick can overlap: a load overtaken by a newer one is dropped.
  async function loadDetail(key) {
    const found = list.find((e) => e.key === key);
    if (!found) return false;
    const mine = ++loads;
    const [element, usage, history] = await Promise.all([api.getElement(found.id), api.elementUsage(found.id), optional(api.elementHistory(found.id))]);
    if (mine !== loads) return detail?.key === key;
    if (key !== shownKey) {
      forking = false;
      adding = false;
      shownKey = key;
    }
    detail = { key, id: found.id, element, usage, history };
    draft = { ...element.params };
    return true;
  }

  // The tile's sample and its meta line follow the draft; the kind stays the saved one so the tile keeps its column.
  function paintTile() {
    const rec = tiles.get(`element:${detail.key}`);
    if (!rec) return;
    const view = { ...detail.element, usage: detail.usage, params: draft };
    rec.tile.update(tileFields(view, elementKind(detail.element)));
    rec.tile.el.querySelector(".tile-shot").replaceChildren(elementSample(view, elementKind(detail.element)));
  }

  // Put the draft into a preview's page: the element's selector with the typed values, after elements.css.
  function paintPreview(p) {
    const doc = p.iframe.contentDocument;
    if (!doc || !doc.head || !detail) return;
    let style = doc.getElementById("drift-element-draft");
    if (!style) {
      style = doc.createElement("style");
      style.id = "drift-element-draft";
    }
    doc.head.appendChild(style);
    const decls = Object.entries(draft).map(([n, v]) => `--${n}: ${v};`).join(" ");
    style.textContent = `[data-drift="${cssString(detail.key)}"] { ${decls} }`;
    p.measure();
  }

  function livePreview(name, value) {
    draft[name] = value;
    const next = elementSample({ ...detail.element, params: draft }, elementKind(detail.element));
    swatch.replaceWith(next);
    swatch = next;
    paintTile();
    for (const p of previews) paintPreview(p);
  }

  async function commit(name, value) {
    try {
      await api.patchElementParams(detail.id, { [name]: value });
    } catch (err) {
      livePreview(name, detail.element.params[name] || "");
      await fail(`Failed to save ${name}`, err);
    }
  }

  const act = (what, fn) => async () => {
    try {
      await fn();
    } catch (err) {
      await fail(what, err);
    }
  };

  function preferredLine(name, diffRow) {
    if (!diffRow || diffRow.preferred == null) return h("span", { class: "preferred" }, "no preferred value yet");
    const drifted = Boolean(diffRow.drifted);
    const undo = h("button", {
      type: "button", class: "link-btn",
      onclick: act("Failed to undo the approval", () => api.deletePref(diffRow.scope, diffRow.scope === "role" ? detail.element.role : detail.key, name)),
    }, "Undo");
    return h("span", { class: "preferred" }, [`preferred: ${diffRow.preferred} (${diffRow.scope})${drifted ? " \u00b7 drifted" : ""} \u00b7 `, undo]);
  }

  function paramRow(name, diffRow) {
    const has = Object.prototype.hasOwnProperty.call(detail.element.params, name);
    const drifted = Boolean(diffRow && diffRow.drifted);
    return h("div", { class: `param-row param-row-edit${drifted ? " drift" : ""}` }, [
      h("span", { class: "name" }, name),
      h("input", {
        value: draft[name] ?? "", placeholder: has ? "" : "not set here", "data-param": name, "data-focus": `param:${name}`, spellcheck: false,
        oninput: (e) => livePreview(name, e.target.value),
        onchange: (e) => commit(name, e.target.value),
      }),
      preferredLine(name, diffRow),
    ]);
  }

  // The add inputs, open only after "+ Value"; Esc or an added value closes them.
  function addRow() {
    const name = h("input", { placeholder: "name", "data-focus": "add:name", spellcheck: false });
    const value = h("input", { placeholder: "value", "data-focus": "add:value", spellcheck: false });
    const add = act("Failed to add the value", async () => {
      const n = name.value.trim().replace(/^--/, "");
      if (!n || !value.value.trim()) return;
      adding = false;
      await api.patchElementParams(detail.id, { [n]: value.value.trim() });
    });
    const onkeydown = (e) => {
      if (e.key === "Enter") add();
      if (e.key === "Escape") { e.stopPropagation(); adding = false; refreshSheet(); }
    };
    name.addEventListener("keydown", onkeydown);
    value.addEventListener("keydown", onkeydown);
    return h("div", { class: "param-add" }, [name, value, h("button", { type: "button", class: "btn", onclick: add }, "Add")]);
  }

  function openAdd() {
    adding = true;
    refreshSheet();
    container.querySelector('[data-focus="add:name"]')?.focus();
  }

  // Approve ▾: every value at a scope, or (with more than one value) one value at a scope.
  function approveItems(element) {
    const set = Object.keys(element.params).sort();
    const scopes = (param) => SCOPES.map(([value, label]) => ({
      key: `approve:${param ?? "*"}:${value}`, label: value === "role" ? `${label} (${element.role})` : label,
      action: act("Failed to approve", () => api.approveElement(detail.id, param ? { param, scope: value } : { scope: value })),
    }));
    return [
      { group: set.length > 1 ? "All values, for" : "Approve for" },
      ...scopes(null),
      ...(set.length > 1 ? ["sep", { group: "One value" }, ...set.map((param) => ({ key: `approve-one:${param}`, label: `${param}\u2026`, submenu: () => [{ group: `${param}, for` }, ...scopes(param)] }))] : []),
    ];
  }

  function approveBtn(element) {
    const btn = h("button", {
      type: "button", class: "btn primary approve-btn", "data-action": "approve",
      onclick: () => openMenu({ anchor: btn, keymap, win, items: approveItems(element) }),
    }, ["Approve", chevronDownIcon()]);
    return btn;
  }

  function forkForm() {
    const variant = h("input", { placeholder: "new variant, e.g. danger", "data-focus": "fork:variant", spellcheck: false });
    const reason = h("input", { placeholder: "why it differs", "data-focus": "fork:reason" });
    const create = act("Failed to fork", async () => {
      const v = variant.value.trim();
      if (!v || !reason.value.trim()) return;
      const made = await api.forkElement(detail.id, { variant: v, reason: reason.value.trim() });
      forking = false;
      await refresh();
      await pick(made.key);
    });
    return sheetSection(
      `Fork ${detail.key}`,
      h("div", { class: "card-meta" }, `A new ${detail.element.role}/\u2026 starting from these values.`),
      h("div", { class: "param-form" }, [variant, reason]),
      h("div", { class: "card-actions" }, [
        h("button", { type: "button", class: "btn", onclick: () => { forking = false; refreshSheet(); } }, "Cancel"),
        h("button", { type: "button", class: "btn primary", onclick: create }, "Create fork"),
      ]),
    );
  }

  function trackPreviews(usage) {
    const files = [];
    for (const u of usage) if (!files.some((f) => f.file === u.file)) files.push(u);
    return files.slice(0, MAX_PREVIEWS).map((u) => preview({
      file: u.file, label: u.host_name ? `${u.host_name} \u00b7 ${u.file}` : u.file,
      crop: u.host_type === "component", pageWidth: u.host_type === "component" ? undefined : 1280, maxWidth: SHEET_W,
      onLoad: paintPreview,
    }));
  }

  function sheetForElement({ element, usage, history }) {
    const diff = Object.fromEntries((element.diff || []).map((r) => [r.param, r]));
    const names = [...new Set([...Object.keys(draft), ...Object.keys(diff)])];
    swatch = elementSample({ ...element, params: draft }, elementKind(element));
    previews = trackPreviews(usage);
    const remove = act("Failed to delete", async () => {
      const n = usage.length;
      const where = n ? ` It is used in ${n} file${n === 1 ? "" : "s"}, which keep their data-drift tag.` : "";
      if (win.confirm(`Delete element "${element.key}", its values and history?${where}`)) await api.deleteElement(detail.id);
    });
    const more = h("button", {
      type: "button", class: "sheet-btn", "data-tip": "More actions", "aria-label": "More actions",
      onclick: () => openMenu({ anchor: more, keymap, win, items: [
        { key: "fork", label: "Fork\u2026", action: () => { forking = true; refreshSheet(); } },
        ...(Object.keys(element.params).length ? [{
          key: "remove-value", label: "Remove a value\u2026",
          submenu: () => Object.keys(element.params).sort().map((name) => ({
            key: `remove:${name}`, label: `Remove ${name}`, danger: true, action: act(`Failed to remove ${name}`, () => api.unsetElementParam(detail.id, name)),
          })),
        }] : []),
        "sep",
        { key: "delete", label: "Delete element", danger: true, action: remove },
      ] }),
    }, dotsIcon());
    const section = h("div", { class: "inspector-section" }, [
      h("div", { class: "section-title" }, "Values"),
      swatch,
      ...names.map((n) => paramRow(n, diff[n])),
      adding ? addRow() : null,
      h("div", { class: "card-actions approve-bar" }, [
        adding ? h("span") : h("button", { type: "button", class: "btn", "data-action": "add-value", onclick: openAdd }, "+ Value"),
        Object.keys(element.params).length ? approveBtn(element) : null,
      ]),
    ]);
    return {
      title: element.key,
      subtitle: element.fork_reason ? `forked: ${element.fork_reason}` : null,
      chips: [statusMark(element.state)],
      tools: [more],
      sections: [forking ? forkForm() : null, section, usedInSection(usage, previews), historySection(history)],
    };
  }

  // ---- side sheet: nothing selected (defaults and a new element) ----------------------------
  function prefRow(p) {
    return h("div", { class: "pref-row" }, [
      h("span", { class: "name" }, p.param),
      h("span", {}, p.value),
      h("button", {
        type: "button", class: "link-btn",
        onclick: act("Failed to undo the approval", () => api.deletePref(p.scope, p.scope_key, p.param)),
      }, "Undo"),
    ]);
  }

  function defaultsSections() {
    const global = prefs.filter((p) => p.scope === "global");
    const roles = new Map();
    for (const p of prefs.filter((x) => x.scope === "role")) roles.set(p.scope_key, [...(roles.get(p.scope_key) || []), p]);
    const none = h("div", { class: "card-meta" }, "None yet. Approve a value for its role or globally and it shows here.");
    return [
      sheetSection(
        "Global defaults",
        h("div", { class: "card-meta" }, "Every element starts from these unless its role or itself says otherwise."),
        ...(global.length ? global.map(prefRow) : [none]),
      ),
      sheetSection(
        "Role defaults",
        ...(roles.size
          ? [...roles].map(([role, rows]) => h("div", { class: "pref-group" }, [h("div", { class: "style-key" }, role), ...rows.map(prefRow)]))
          : [none.cloneNode(true)]),
      ),
      newElementSection(),
    ];
  }

  function newElementSection() {
    const role = h("input", { placeholder: "role, e.g. button", "data-focus": "new:role", spellcheck: false });
    const variant = h("input", { placeholder: "variant, e.g. primary", "data-focus": "new:variant", spellcheck: false });
    const create = act("Failed to create the element", async () => {
      if (!role.value.trim() || !variant.value.trim()) return;
      const made = await api.createElement(role.value.trim(), variant.value.trim());
      await refresh();
      await pick(made.key);
    });
    const onkeydown = (e) => { if (e.key === "Enter") create(); };
    role.addEventListener("keydown", onkeydown);
    variant.addEventListener("keydown", onkeydown);
    return sheetSection(
      "New element",
      h("div", { class: "param-form" }, [role, variant]),
      h("div", { class: "card-actions" }, [h("span"), h("button", { type: "button", class: "btn primary", onclick: create }, "Create")]),
    );
  }

  // selId is an element tile, or null (I / the nav: the defaults, or the last selected element).
  function inspector(selId) {
    previews = [];
    const key = selId ? selId.slice("element:".length) : null;
    if (detail && key === detail.key) return sheetForElement(detail);
    return { title: "Elements", sections: defaultsSections() };
  }

  const refreshSheet = () => keepingFocus(container, () => canvas.refreshInspector());

  async function pick(key) {
    wanted = key;
    try {
      if (!(await loadDetail(key))) return;
    } catch (err) {
      win.alert(`Failed to load ${key}: ${err.message}`);
      return;
    }
    canvas.select(`element:${key}`);
    canvas.showSheet();
  }

  // ---- pill: one filter button; its menu lists every filter with its count ---------------------
  const filterLabel = h("span");
  const filterBtn = h("button", {
    type: "button", class: "zoom-btn filter-btn", "data-tip": "Filter", "data-tip-place": "above", "aria-label": "Filter",
    onclick: () => openMenu({
      anchor: filterBtn, keymap, win,
      items: FILTERS.map(([value, label, test]) => ({
        key: `filter:${value}`, label, current: value === filter, hint: String(list.filter(test).length),
        action: () => { filter = value; show(list); },
      })),
    }),
  }, [filterLabel, chevronDownIcon()]);

  // The button names the filter in use, with its count unless it is All.
  function paintFilters() {
    const [value, label, test] = FILTERS.find(([v]) => v === filter);
    filterLabel.textContent = value === "all" ? label : `${label} ${list.filter(test).length}`;
    filterBtn.setAttribute("aria-pressed", String(value !== "all"));
  }

  const canvas = createCanvas(container, {
    keymap, win, help: LIST_HELP, emptyNote, inspector, pillExtras: [filterBtn],
    onPick: (id) => pick(id.slice("element:".length)),
  });

  // ---- tiles ------------------------------------------------------------------------
  function tileFor(el, kind, rect) {
    const id = `element:${el.key}`;
    const sig = JSON.stringify([el.params, kind, el.state, (el.usage || []).length]);
    let rec = tiles.get(id);
    if (!rec) {
      const tile = createTile({ id, ...tileFields(el, kind), thumb: elementSample(el, kind), data: tileData(el, kind) });
      rec = { tile, sig };
      tiles.set(id, rec);
    } else if (rec.sig !== sig) {
      rec.sig = sig;
      rec.tile.update(tileFields(el, kind));
      rec.tile.el.querySelector(".tile-shot").replaceChildren(elementSample(el, kind));
      Object.assign(rec.tile.el.dataset, tileData(el, kind));
    }
    rec.tile.rect = () => rect;
    return rec.tile;
  }

  function show(elements) {
    const test = FILTERS.find(([value]) => value === filter)[2];
    const groups = KINDS.map((kind) => ({
      kind,
      list: elements.filter(test).map((el) => ({ el, kind: elementKind(el) })).filter((e) => e.kind === kind)
        .sort((a, b) => (a.el.key < b.el.key ? -1 : a.el.key > b.el.key ? 1 : 0)),
    })).filter((g) => g.list.length);
    const rects = columnsLayout(groups.map((g) => g.list.length), TILE);
    const items = groups.flatMap((g, c) => g.list.map((e, r) => tileFor(e.el, g.kind, rects[c][r])));
    const ids = new Set(items.map((t) => t.id));
    for (const id of [...tiles.keys()]) if (!ids.has(id)) tiles.delete(id);
    keepingFocus(container, () => canvas.setItems(items));
    canvas.overlay(groups.map((g, c) => {
      const head = h("div", { class: "kind-head" }, KIND_LABEL[g.kind]);
      head.style.left = `${c * (TILE.w + TILE.colGap)}px`;
      return head;
    }));
    paintFilters();
  }

  async function refresh() {
    [list, prefs] = await Promise.all([api.listElements(), optional(api.listPrefs())]);
    if (wanted) {
      try {
        // false when the element is gone: the sheet falls back to the defaults
        if (!(await loadDetail(wanted))) wanted = detail = null;
      } catch (err) {
        win.alert(`Failed to load ${wanted}: ${err.message}`);
      }
    }
    show(list);
    if (detail) paintTile(); // an unsaved draft gave way to the saved values: the tile follows
  }

  [list, prefs] = await Promise.all([api.listElements(), optional(api.listPrefs())]);
  show(list);
  if (params.key) await pick(params.key);
  return { data: refresh, elements: refresh, dispose: canvas.dispose };
}

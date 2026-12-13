// pill.js — the floating top-centre nav pill on every route (d-042, d-043).
// Left to right: icon-only Find, tabs, then on a screen or flow board [< name n / N >] to step
// through that tab's entities in creation order (d-047), an icon-only Info toggle for
// the board's side sheet, and an icon-only grid Back to the list (Backspace does the same from
// the board). Info talks to the board's canvas over document events (see canvas.js):
// it sends "drift:info-toggle" and mirrors "drift:info-state" in aria-pressed. Keys go through
// keys.js with scope "global" (d-049), so they stay silent in text fields.

import { h } from "/ui/js/dom.js";
import { icon, infoIcon } from "/ui/js/icons.js";

const TABS = [
  { name: "elements", label: "Elements" },
  { name: "components", label: "Components" },
  { name: "screens", label: "Screens" },
  { name: "flows", label: "Flows" },
];

// Detail routes (singular) map to the list route (plural) they sit under. Elements and components
// have none: each tab is one board, so only screens and flows get the stepper, Info and Back.
const DETAIL_TO_LIST = { screen: "screens", flow: "flows" };
const ENTITY_ROUTES = new Set(["screen", "flow"]);

const chevronLeft = () => icon(["path", { d: "M10.25 3.5 5.75 8l4.5 4.5" }]);
const gridIcon = () => icon(
  ["rect", { x: 2.5, y: 2.5, width: 4, height: 4, rx: 1 }], ["rect", { x: 9.5, y: 2.5, width: 4, height: 4, rx: 1 }],
  ["rect", { x: 2.5, y: 9.5, width: 4, height: 4, rx: 1 }], ["rect", { x: 9.5, y: 9.5, width: 4, height: 4, rx: 1 }],
);
const chevronRight = () => icon(["path", { d: "M5.75 3.5 10.25 8l-4.5 4.5" }]);
const chevronUpDown = () => icon(["path", { d: "M5 6.5 8 3.5l3 3M5 9.5l3 3 3-3" }]);
const chevronDown = () => { const svg = icon(["path", { d: "M4 6l4 4 4-4" }]); svg.setAttribute("class", "pill-caret"); return svg; };
const searchIcon = () => icon(["circle", { cx: 7, cy: 7, r: 4.6 }], ["path", { d: "M10.5 10.5 14 14" }]);

// Every searchable thing of one tab as {label, hash}, in creation order.
async function loadTab(api, tab) {
  if (tab === "elements") {
    const items = (await api.listElements()).slice().sort((a, b) => a.id - b.id);
    return items.map((e) => ({ id: e.id, key: e.key, label: e.key, hash: `#/elements?key=${encodeURIComponent(e.key)}` }));
  }
  const type = tab.slice(0, -1);
  const list = { screen: api.listScreens, component: api.listComponents, flow: api.listFlows }[type];
  const items = (await list()).slice().sort((a, b) => a.id - b.id);
  // Components are lanes of one board: find scrolls to the lane and opens its sheet.
  const hashOf = (id) => (type === "component" ? `#/components?focus=${id}` : `#/${type}?id=${id}`);
  return items.map((e) => ({ id: e.id, label: e.name, hash: hashOf(e.id) }));
}

// A modal-ish popup with a filter input and a keyboard-driven result list.
// render(query) returns [{label, hint?, group?, current?, hash}]; Esc or an outside click closes it.
function openPicker({ host, className, placeholder, render, onClose, tilesWhenEmpty = false }) {
  let index = 0;
  // True while the query is empty: the next paint puts the highlight on the current row.
  let seekCurrent = true;
  let rows = [];
  const input = h("input", { type: "search", placeholder, autocomplete: "off", spellcheck: false });
  const list = h("div", { class: "pick-list" });
  const box = h("div", { class: `pick ${className}`, role: "dialog", "aria-label": placeholder }, [input, list]);
  const outside = (e) => { if (!box.contains(e.target) && !e.target.closest(".pill")) close(); };

  function close() {
    document.removeEventListener("pointerdown", outside, true);
    box.remove();
    onClose();
  }

  function paint() {
    rows = render(input.value.trim().toLowerCase());
    // Phone only (CSS): an unfiltered element list shows as two-column tiles.
    list.classList.toggle("tiles", tilesWhenEmpty && input.value.trim() === "");
    if (seekCurrent) { index = Math.max(0, rows.findIndex((row) => row.current)); seekCurrent = false; }
    index = Math.max(0, Math.min(index, rows.length - 1));
    list.replaceChildren();
    let group = null;
    rows.forEach((row, i) => {
      if (row.group && row.group !== group) {
        group = row.group;
        list.appendChild(h("div", { class: "pick-group" }, group));
      }
      list.appendChild(h("a", {
        class: `pick-row${i === index ? " hi" : ""}${row.current ? " cur" : ""}`,
        href: row.hash,
        onclick: () => close(),
      }, [row.label, row.hint ? h("span", { class: "pick-hint" }, row.hint) : null]));
    });
    if (!rows.length) list.appendChild(h("div", { class: "pick-none" }, "No match"));
    list.querySelector(".hi")?.scrollIntoView?.({ block: "nearest" });
  }

  input.addEventListener("input", () => { index = 0; seekCurrent = input.value.trim() === ""; paint(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowDown") index = rows.length ? (index + 1) % rows.length : 0;
    else if (e.key === "ArrowUp") index = rows.length ? (index - 1 + rows.length) % rows.length : 0;
    else if (e.key === "Enter") { const row = rows[index]; if (row) { location.hash = row.hash; close(); } }
    else return;
    e.preventDefault();
    if (e.key.startsWith("Arrow")) paint();
  });

  host.appendChild(box);
  document.addEventListener("pointerdown", outside, true);
  paint();
  input.focus();
  return { close, repaint: paint, box };
}

export function createPill({ api, keymap, route, params }) {
  const listTab = DETAIL_TO_LIST[route] || route;
  const onBoard = ENTITY_ROUTES.has(route);
  let picker = null;
  let disposed = false;
  let siblings = [];
  const isCurrent = (s) => (params.key ? s.key === params.key : s.id === Number(params.id));

  const tabs = TABS.map((t) => h("a", { class: `tab${t.name === listTab ? " on" : ""}`, href: `#/${t.name}`, "aria-current": t.name === listTab ? "page" : null }, t.label));
  // Phone: the tabs fold into a menu under the current tab's name (CSS); on desktop the menu button is hidden.
  const tabsBox = h("div", { class: "pill-tabs" }, tabs);
  const menuBtn = h("button", {
    class: "pill-menu", type: "button", "aria-label": "Menu", "aria-haspopup": "true",
    onclick: () => el.classList.toggle("menu-open"),
  }, [h("span", {}, TABS.find((t) => t.name === listTab)?.label || ""), chevronDown()]);
  const closeMenu = (e) => { if (!e.target.closest(".pill-menu, .pill-tabs")) el.classList.remove("menu-open"); };
  document.addEventListener("pointerdown", closeMenu, true);
  const slot = h("span", { class: "pill-step" });
  const findBtn = h("button", { class: "pill-find", type: "button", "aria-label": "Find", "data-tip": "Find", "data-key": "/", onclick: () => openFind() }, searchIcon());
  const backLabel = TABS.find((t) => t.name === listTab)?.label || "list";
  const backBtn = onBoard
    ? h("a", { class: "pill-back", href: `#/${listTab}`, "aria-label": `Back to ${backLabel}`, "data-tip": `Back to ${backLabel}`, "data-key": "\u232b" }, gridIcon())
    : null;
  const infoBtn = onBoard
    ? h("button", { class: "pill-info", type: "button", "aria-label": "Info", "aria-pressed": "false", "data-tip": "Info", "data-key": "I", onclick: () => document.dispatchEvent(new CustomEvent("drift:info-toggle")) }, infoIcon())
    : null;
  const onInfoState = (e) => infoBtn.setAttribute("aria-pressed", String(e.detail.open && e.detail.subject === "board"));
  if (infoBtn) document.addEventListener("drift:info-state", onInfoState);
  const dropHost = h("div", { class: "pick-host" });
  const el = h("div", { class: "pill-wrap" }, [
    h("div", { class: "pill" }, [findBtn, h("span", { class: "sep" }), menuBtn, tabsBox, slot, ...(onBoard ? [h("span", { class: "sep" }), infoBtn, backBtn] : [])]),
    dropHost,
  ]);

  function closePicker() {
    picker?.close();
  }

  function openFind() {
    closePicker();
    const tabsData = new Map();
    const open = openPicker({
      host: dropHost,
      className: "find",
      placeholder: "Find screens, components, flows, elements",
      onClose: () => { picker = null; },
      render: (q) => TABS.flatMap((t) => (tabsData.get(t.name) || [])
        .filter((it) => it.label.toLowerCase().includes(q))
        .map((it) => ({ ...it, group: t.label }))),
    });
    picker = open;
    Promise.all(TABS.map(async (t) => tabsData.set(t.name, await loadTab(api, t.name).catch(() => []))))
      .then(() => { if (picker === open) open.repaint(); });
  }

  function openSwitcher() {
    closePicker();
    const open = openPicker({
      host: dropHost,
      className: "switch",
      tilesWhenEmpty: listTab === "elements",
      placeholder: `Filter ${listTab} (${siblings.length})`,
      onClose: () => { picker = null; nameBtn?.classList.remove("open"); },
      render: (q) => siblings
        .filter((it) => it.label.toLowerCase().includes(q))
        .map((it) => ({ ...it, current: isCurrent(it) })),
    });
    picker = open;
    nameBtn?.classList.add("open");
  }

  let nameBtn = null;

  // Wraps around; a lone sibling has nowhere to go.
  function stepBoard(direction) {
    const at = siblings.findIndex(isCurrent);
    if (at < 0 || siblings.length < 2) return;
    location.hash = siblings[(at + direction + siblings.length) % siblings.length].hash;
  }

  function mountStepper() {
    const at = siblings.findIndex(isCurrent);
    if (at < 0) return;
    nameBtn = h("button", { class: "pill-name", type: "button", "aria-label": "Switch board", "data-tip": "Switch board", "data-key": "S", onclick: () => (picker ? closePicker() : openSwitcher()) }, [
      h("span", { class: "pill-name-text" }, siblings[at].label),
      h("span", { class: "cnt" }, `${at + 1} / ${siblings.length}`),
      chevronUpDown(),
    ]);
    slot.replaceChildren(
      h("span", { class: "sep" }),
      h("button", { class: "stp", type: "button", "aria-label": "Previous", "data-tip": "Previous", "data-key": "[", onclick: () => stepBoard(-1) }, chevronLeft()),
      nameBtn,
      h("button", { class: "stp", type: "button", "aria-label": "Next", "data-tip": "Next", "data-key": "]", onclick: () => stepBoard(1) }, chevronRight()),
    );
  }

  if (onBoard) {
    loadTab(api, listTab).then((items) => {
      if (disposed) return;
      siblings = items;
      mountStepper();
    }).catch(() => {});
  }

  const unbind = keymap.bind({
    "/": openFind,
    s: () => { if (nameBtn) openSwitcher(); },
    "[": () => { if (nameBtn) stepBoard(-1); },
    "]": () => { if (nameBtn) stepBoard(1); },
  }, "global");

  return { el, dispose() { disposed = true; unbind(); closePicker(); document.removeEventListener("pointerdown", closeMenu, true); document.removeEventListener("drift:info-state", onInfoState); } };
}

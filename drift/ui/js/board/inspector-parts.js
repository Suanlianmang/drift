// board/inspector-parts.js — side-sheet pieces shared by the variant board, the
// flow board and the element board. Each inspector(selId) returns
// {title, chips, tools, sections}: canvas.js wraps them in the sheet shell (header
// with the close button, scrolling body). Here: the entity header, the About
// and Structure sections, and the decision log.

import { h } from "/ui/js/dom.js";
import { dotsIcon } from "/ui/js/icons.js";

export function sheetSection(title, ...children) {
  return h("div", { class: "inspector-section" }, [h("div", { class: "section-title" }, title), ...children.filter(Boolean)]);
}

export function factList(rows) {
  return h("dl", { class: "inspector-facts" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
}

// "2026-12-12 08:39:57" -> "Dec 12", or "Dec 12, 2025" for another year than the current one.
function shortDate(stamp) {
  const [year, month, day] = stamp.slice(0, 10).split("-").map(Number);
  const date = new Date(year, month - 1, day);
  const withYear = year !== new Date().getFullYear();
  return date.toLocaleDateString("en-US", withYear ? { month: "short", day: "numeric", year: "numeric" } : { month: "short", day: "numeric" });
}

function deltaRow(delta) {
  const description = delta.reason
    || [delta.target, delta.from_val && delta.to_val ? `${delta.from_val} → ${delta.to_val}` : null].filter(Boolean).join(": ")
    || delta.type;
  return h("div", { class: "delta-row" }, [
    h("span", { class: "delta-time" }, shortDate(delta.created_at)),
    h("span", {}, description),
  ]);
}

// Header of the entity-level card: name, status, "needs review", and the ⋯ actions button.
export function entityHead(entity, { onMore }) {
  const more = h("button", { type: "button", class: "sheet-btn", "data-tip": "More actions", "aria-label": "More actions", onclick: () => onMore(more) }, dotsIcon());
  return {
    title: entity.name,
    chips: [
      h("span", { class: "sheet-chip" }, entity.status),
      entity.needs_review ? h("span", { class: "rv" }, "needs review") : null,
    ],
    tools: [more],
  };
}

export function aboutSection(entity) {
  const rows = [
    ["Description", entity.description], ["Usage", entity.usage], ["Hypothesis", entity.hypothesis],
    ["Focus", entity.focus], ["Rationale", entity.rationale],
  ].filter(([, v]) => v);
  return rows.length ? sheetSection("About", factList(rows)) : null;
}

// A screen's parent, children and components; a component's screens (used_in). `names` maps screen id -> name; an id it
// cannot resolve is left out rather than shown as a number.
export function structureSection(entity, names) {
  const nameOf = (id) => names.get(id);
  const parent = nameOf(entity.parent_id);
  const children = (entity.children || []).map(nameOf).filter(Boolean);
  const components = (entity.components || []).map((c) => c.name);
  const usedIn = (entity.used_in || []).map((s) => s.name);
  const rows = [
    parent ? ["Parent", parent] : null,
    children.length ? ["Children", children.join(", ")] : null,
    components.length ? ["Components", h("span", {}, components.map((c) => h("span", { class: "sheet-chip" }, c)))] : null,
    usedIn.length ? ["Used in", h("span", {}, usedIn.map((s) => h("span", { class: "sheet-chip" }, s)))] : null,
  ].filter(Boolean);
  return rows.length ? sheetSection("Structure", factList(rows)) : null;
}

export function deltaLog(deltas) {
  return sheetSection(
    `Decision log · ${deltas.length}`,
    deltas.length
      ? h("div", { class: "delta-list" }, deltas.map(deltaRow))
      : h("div", { class: "card-meta" }, "No decisions logged yet."),
  );
}

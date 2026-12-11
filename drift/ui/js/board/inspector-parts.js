// board/inspector-parts.js — inspector sections shared by the variant board and
// the flow board: the entity facts and the decision log.

import { h } from "/ui/js/dom.js";

function deltaRow(delta) {
  const description = delta.reason
    || [delta.target, delta.from_val && delta.to_val ? `${delta.from_val} → ${delta.to_val}` : null].filter(Boolean).join(": ")
    || delta.type;

  return h("div", { class: "delta-row" }, [
    h("span", { class: "delta-time" }, delta.created_at),
    h("span", { class: "badge" }, delta.type),
    h("span", {}, description),
  ]);
}

export function entitySection(entity, { onMore }) {
  const rows = [["Hypothesis", entity.hypothesis], ["Focus", entity.focus], ["Rationale", entity.rationale]].filter(([, v]) => v);
  const more = h("button", { type: "button", class: "btn", onclick: () => onMore(more) }, "More actions");
  return h("div", { class: "inspector-section" }, [
    h("div", { class: "inspector-name" }, [
      h("span", { class: "inspector-title" }, entity.name),
      h("span", { class: `badge status-${entity.status}` }, entity.status),
    ]),
    entity.needs_review ? h("div", { class: "card-meta" }, h("span", { class: "rv" }, "needs review")) : null,
    rows.length ? h("dl", { class: "inspector-facts" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])) : null,
    h("div", { class: "card-actions" }, more),
  ]);
}

export function deltaLog(deltas) {
  return h("div", { class: "inspector-section" }, [
    h("div", { class: "section-title" }, `Decision log (${deltas.length})`),
    deltas.length
      ? h("div", { class: "delta-list" }, deltas.map(deltaRow))
      : h("div", { class: "card-meta" }, "No decisions logged yet."),
  ]);
}

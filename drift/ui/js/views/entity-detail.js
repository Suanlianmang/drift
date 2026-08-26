// views/entity-detail.js — #/screen, #/component, #/flow: one entity's own
// detail page. Mirrors views/elements.js's element (singular) detail route
// alongside its elements (plural) list route.
//
// Two sections: header (name/status/rationale/hypothesis/focus), all
// variants (not just the selected one) with a view link and a per-variant
// select action, and a decision log (this entity's deltas, newest first).

import { h, previewIframe } from "/ui/js/dom.js";

function entityHeader(entity) {
  const notes = [
    entity.hypothesis ? `Hypothesis: ${entity.hypothesis}` : null,
    entity.focus ? `Focus: ${entity.focus}` : null,
    entity.rationale ? `Rationale: ${entity.rationale}` : null,
  ].filter(Boolean);

  return h("div", { class: "entity-header" }, [
    h("div", { class: "section-title" }, entity.name),
    h("div", { class: "card-meta" }, [
      h("span", { class: `badge status-${entity.status}` }, entity.status),
    ]),
    notes.length ? h("div", { class: "entity-notes" }, notes.map((line) => h("div", {}, line))) : null,
  ]);
}

function variantCard(entityType, entity, variant, actions) {
  const isSelected = variant.file === entity.selected_file;
  const viewHref = `/design/${variant.file}`;

  return h("div", { class: "card" }, [
    h("div", { class: "card-preview" }, [
      previewIframe({ src: viewHref }),
      h("a", { class: "card-view-link", href: viewHref, target: "_blank", rel: "noopener" }),
    ]),
    h("div", { class: "card-body" }, [
      h("a", { class: "card-title", href: viewHref, target: "_blank", rel: "noopener" }, variant.label || variant.file),
      h("div", { class: "card-meta" }, [
        isSelected ? h("span", { class: "badge status-approved" }, "selected") : h("span", { class: "badge" }, variant.file),
      ]),
      variant.rationale ? h("div", { class: "card-meta" }, variant.rationale) : null,
      h("div", { class: "card-actions" }, [
        isSelected
          ? null
          : h("button", { class: "btn", onclick: () => actions.selectVariant(variant) }, "Select this variant"),
      ]),
    ]),
  ]);
}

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

export function entityDetailView(entityType, label) {
  return async function render(container, { api, params, rerender }) {
    const id = Number(params.id);
    if (!id) {
      container.appendChild(h("div", { class: "empty-state" }, `No ${entityType} id given.`));
      return;
    }

    const [entity, deltas] = await Promise.all([
      api.getEntity(entityType, id),
      api.entityDeltas(entityType, id),
    ]);
    if (!entity) {
      container.appendChild(h("div", { class: "empty-state" }, `${label} #${id} not found.`));
      return;
    }

    const variants = entity.variants || [];

    async function selectVariant(variant) {
      try {
        await api.selectVariant(entityType, variant.id);
        // Success broadcasts an SSE "reload" event (server/app.py's
        // _delegate, any non-elements /api/* mutation) which every
        // connected client — including this tab — turns into a full
        // location.reload(); no local rerender needed on the happy path.
      } catch (err) {
        alert(`Failed to select variant: ${err.message}`);
        await rerender();
      }
    }

    container.appendChild(
      h("div", {}, [
        entityHeader(entity),
        h("div", { class: "section-title" }, `Variants (${variants.length})`),
        variants.length
          ? h("div", { class: "grid" }, variants.map((v) => variantCard(entityType, entity, v, { selectVariant })))
          : h("div", { class: "empty-state" }, "No variants yet."),
        h("div", { class: "section-title" }, `Decision log (${deltas.length})`),
        deltas.length
          ? h("div", { class: "delta-list" }, deltas.map(deltaRow))
          : h("div", { class: "empty-state" }, "No decisions logged yet."),
      ])
    );
  };
}

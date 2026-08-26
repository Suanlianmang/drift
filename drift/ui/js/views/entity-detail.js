// views/entity-detail.js — #/screen, #/component, #/flow: one entity's own
// detail page. Mirrors views/elements.js's element (singular) detail route
// alongside its elements (plural) list route.
//
// Three sections: header (name/status/rationale/hypothesis/focus), all
// variants (not just the selected one) with a per-variant select action,
// a decision log (this entity's deltas, newest first), and a compare
// section scoped to *this entity's own variants* — check 2-4 variants
// above and their rendered files appear side by side below. Compare
// selection is local page state (module-level, keyed per entity), not the
// removed global store.compareSelection.

import { h } from "/ui/js/dom.js";

const COMPARE_MAX = 4;

// Keyed per entity so navigating from one entity's detail page to another's
// (without an intervening full reload) starts with an empty selection
// instead of leaking the previous entity's variant ids.
let compareState = { key: null, ids: [] };

function compareStateFor(entityType, entityId) {
  const key = `${entityType}:${entityId}`;
  if (compareState.key !== key) compareState = { key, ids: [] };
  return compareState;
}

function toggleCompareId(state, variantId) {
  const index = state.ids.indexOf(variantId);
  if (index >= 0) {
    state.ids.splice(index, 1);
    return;
  }
  if (state.ids.length >= COMPARE_MAX) return;
  state.ids.push(variantId);
}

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

function variantCard(entityType, entity, variant, state, actions) {
  const isSelected = variant.file === entity.selected_file;
  const checked = state.ids.includes(variant.id);

  return h("div", { class: "card" }, [
    h("div", { class: "card-preview" }, [
      h("iframe", { src: `/design/${variant.file}`, tabIndex: -1 }),
    ]),
    h("div", { class: "card-body" }, [
      h("div", { class: "card-title" }, variant.label || variant.file),
      h("div", { class: "card-meta" }, [
        isSelected ? h("span", { class: "badge status-approved" }, "selected") : h("span", { class: "badge" }, variant.file),
      ]),
      variant.rationale ? h("div", { class: "card-meta" }, variant.rationale) : null,
      h("div", { class: "card-actions" }, [
        h("label", { class: "compare-check" }, [
          h("input", {
            type: "checkbox",
            checked,
            onclick: () => {
              toggleCompareId(state, variant.id);
              actions.rerender();
            },
          }),
          " Compare",
        ]),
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

function compareSection(entity, state) {
  if (state.ids.length < 2) {
    return h("div", { class: "empty-state" }, "Check 2-4 variants above to compare them side by side.");
  }
  const selected = state.ids
    .map((id) => (entity.variants || []).find((v) => v.id === id))
    .filter(Boolean);

  return h("div", { class: "grid" }, selected.map((variant) =>
    h("div", { class: "card" }, [
      h("div", { class: "card-preview", style: { aspectRatio: "16 / 10" } }, [
        h("iframe", { src: `/design/${variant.file}`, tabIndex: -1 }),
      ]),
      h("div", { class: "card-body" }, [
        h("div", { class: "card-title" }, variant.label || variant.file),
      ]),
    ])
  ));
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

    const state = compareStateFor(entityType, id);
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
          ? h("div", { class: "grid" }, variants.map((v) => variantCard(entityType, entity, v, state, { rerender, selectVariant })))
          : h("div", { class: "empty-state" }, "No variants yet."),
        h("div", { class: "section-title" }, "Compare"),
        compareSection(entity, state),
        h("div", { class: "section-title" }, `Decision log (${deltas.length})`),
        deltas.length
          ? h("div", { class: "delta-list" }, deltas.map(deltaRow))
          : h("div", { class: "empty-state" }, "No decisions logged yet."),
      ])
    );
  };
}

// views/entities.js — generic card-grid view shared by screens/components/flows.

import { h } from "/ui/js/dom.js";
import { store } from "/ui/js/store.js";

function previewFor(item) {
  if (!item.selected_file) return null;
  return h("iframe", { src: `/design/${item.selected_file}`, tabIndex: -1 });
}

function isSelected(item) {
  return store.state.compareSelection.some((s) => s.entityId === item.id && s.entityType === item.__type);
}

function toggleCompare(item) {
  const current = store.state.compareSelection;
  const already = current.find((s) => s.entityId === item.id && s.entityType === item.__type);
  if (already) {
    store.set({ compareSelection: current.filter((s) => s !== already) });
    return;
  }
  if (current.length >= 4 || !item.selected_file) return;
  const variant = (item.variants || []).find((v) => v.file === item.selected_file);
  store.set({
    compareSelection: [
      ...current,
      {
        entityId: item.id,
        entityType: item.__type,
        variantId: variant ? variant.id : null,
        label: item.name,
      },
    ],
  });
}

function entityCard(item) {
  const preview = previewFor(item);
  // Viewing (open the design) and compare-selection are different actions —
  // give each its own click target instead of overloading the whole card.
  const viewHref = item.selected_file ? `/design/${item.selected_file}` : null;
  const selected = isSelected(item);
  const canToggleCompare = selected || !!item.selected_file;

  return h("div", { class: "card" }, [
    h("div", { class: "card-preview" }, [
      preview || h("div", { class: "empty-state" }, "no variant"),
      viewHref ? h("a", { class: "card-view-link", href: viewHref, target: "_blank", rel: "noopener" }) : null,
      h("input", {
        type: "checkbox",
        class: "card-compare-toggle",
        checked: selected,
        disabled: !canToggleCompare,
        title: selected ? "Remove from compare" : "Add to compare",
        onclick: () => toggleCompare(item),
      }),
    ]),
    h("div", { class: "card-body" }, [
      viewHref
        ? h("a", { class: "card-title", href: viewHref, target: "_blank", rel: "noopener" }, item.name)
        : h("div", { class: "card-title" }, item.name),
      h("div", { class: "card-meta" }, [
        h("span", { class: `badge status-${item.status}` }, item.status),
      ]),
    ]),
  ]);
}

export function entityListView(entityType, label) {
  return async function render(container, { api }) {
    const items = await ({ screen: api.listScreens, component: api.listComponents, flow: api.listFlows })[entityType]();
    items.forEach((item) => { item.__type = entityType; });

    container.appendChild(
      h("div", {}, [
        h("div", { class: "section-title" }, `${label} (${items.length})`),
        items.length
          ? h("div", { class: "grid" }, items.map(entityCard))
          : h("div", { class: "empty-state" }, `No ${label.toLowerCase()} yet.`),
      ])
    );
  };
}

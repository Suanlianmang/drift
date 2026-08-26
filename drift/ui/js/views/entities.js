// views/entities.js — generic card-grid view shared by screens/components/flows.
//
// Each card offers two distinct actions: view (open the currently selected
// variant's rendered file directly) and Details (open this entity's own
// detail page — all its variants, decision log, and a compare section
// scoped to just this entity, see views/entity-detail.js). There is no
// cross-entity compare here — comparing different screens' single selected
// variants against each other was the wrong axis; comparing one entity's
// own variants belongs on its detail page.

import { h, previewIframe } from "/ui/js/dom.js";

function previewFor(item) {
  if (!item.selected_file) return null;
  return previewIframe({ src: `/design/${item.selected_file}` });
}

function entityCard(item) {
  const preview = previewFor(item);
  const viewHref = item.selected_file ? `/design/${item.selected_file}` : null;
  const detailHref = `#/${item.__type}?id=${item.id}`;

  return h("div", { class: "card" }, [
    h("div", { class: "card-preview" }, [
      preview || h("div", { class: "empty-state" }, "no variant"),
      viewHref ? h("a", { class: "card-view-link", href: viewHref, target: "_blank", rel: "noopener" }) : null,
    ]),
    h("div", { class: "card-body" }, [
      viewHref
        ? h("a", { class: "card-title", href: viewHref, target: "_blank", rel: "noopener" }, item.name)
        : h("div", { class: "card-title" }, item.name),
      h("div", { class: "card-meta" }, [
        h("span", { class: `badge status-${item.status}` }, item.status),
      ]),
      h("div", { class: "card-actions" }, [
        h("a", { class: "btn", href: detailHref }, "Details"),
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

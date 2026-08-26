// views/compare.js — #/compare: side-by-side view of up to 4 selected variants.
// Dedicated route, not a modal, per design guidance (full screen when
// comparing, no competing information).

import { h } from "/ui/js/dom.js";
import { store } from "/ui/js/store.js";

async function findVariantFile(api, selection) {
  const list = await ({ screen: api.listScreens, component: api.listComponents, flow: api.listFlows })[selection.entityType]();
  const entity = list.find((e) => e.id === selection.entityId);
  if (!entity) return null;
  const variant = (entity.variants || []).find((v) => v.id === selection.variantId) || (entity.variants || [])[0];
  return variant ? variant.file : null;
}

export async function compareView(container, { api }) {
  const selection = store.state.compareSelection;

  if (selection.length === 0) {
    container.appendChild(
      h("div", { class: "empty-state" }, "Select up to 4 variants from Elements, Components, Screens, or Flows to compare them here.")
    );
    return;
  }

  const files = await Promise.all(selection.map((s) => findVariantFile(api, s)));

  container.appendChild(
    h("div", {}, [
      h("div", { class: "section-title" }, `Compare (${selection.length})`),
      h("div", { class: "grid" }, selection.map((s, i) =>
        h("div", { class: "card" }, [
          h("div", { class: "card-preview", style: { aspectRatio: "16 / 10" } },
            files[i] ? [h("iframe", { src: `/design/${files[i]}`, tabIndex: -1 })] : [h("div", { class: "empty-state" }, "no file")]),
          h("div", { class: "card-body" }, [
            h("div", { class: "card-title" }, s.label),
            h("button", { class: "btn", onclick: () => store.set({ compareSelection: store.state.compareSelection.filter((x) => x !== s) }) }, "Remove"),
          ]),
        ])
      )),
    ])
  );
}

export function compareBar(navigate) {
  const selection = store.state.compareSelection;
  if (selection.length < 2) return null;
  return h("div", { class: "compare-bar" }, [
    h("span", {}, `${selection.length} selected for compare`),
    h("button", { class: "btn primary", onclick: () => navigate("compare") }, "Compare"),
    h("button", { class: "btn", onclick: () => store.set({ compareSelection: [] }) }, "Clear"),
  ]);
}

// main.js — bootstrap: nav, hash router, SSE live reload.

import { api } from "/ui/js/api.js";
import { h, mount } from "/ui/js/dom.js";
import { createRouter } from "/ui/js/router.js";
import { connectSSE } from "/ui/js/sse.js";
import { store } from "/ui/js/store.js";
import { elementDetailView, elementsListView } from "/ui/js/views/elements.js";
import { entityListView } from "/ui/js/views/entities.js";
import { entityDetailView } from "/ui/js/views/entity-detail.js";

// Nav order per design decision: systems (elements, components) before
// screens, flows last.
const NAV = [
  { name: "elements", label: "Elements" },
  { name: "components", label: "Components" },
  { name: "screens", label: "Screens" },
  { name: "flows", label: "Flows" },
];

// Detail routes (singular) map back to the list route (plural) they belong
// under, so the topbar highlights the right tab — mirrors elements/element.
const DETAIL_TO_LIST_ROUTE = {
  element: "elements",
  component: "components",
  screen: "screens",
  flow: "flows",
};

const VIEWS = {
  elements: elementsListView,
  element: elementDetailView,
  components: entityListView("component", "Components"),
  screens: entityListView("screen", "Screens"),
  flows: entityListView("flow", "Flows"),
  component: entityDetailView("component", "Component"),
  screen: entityDetailView("screen", "Screen"),
  flow: entityDetailView("flow", "Flow"),
};

const root = document.getElementById("app");
let router;

// Detail routes are one level deep — the flat 4-item nav doesn't tell you
// where you came from, so it's replaced with a single back link to the
// list route instead of staying present redundantly alongside it.
function topbar(name) {
  const listRoute = DETAIL_TO_LIST_ROUTE[name];
  if (listRoute) {
    const listItem = NAV.find((item) => item.name === listRoute);
    return h("div", { class: "topbar topbar-detail" }, [
      h("a", { class: "back-link", href: `#/${listRoute}` }, `← Back to ${listItem.label}`),
    ]);
  }

  return h("div", { class: "topbar" }, [
    h("nav", { class: "nav" }, NAV.map((item) =>
      h("a", { href: `#/${item.name}`, class: item.name === name ? "active" : "" }, item.label)
    )),
  ]);
}

async function renderRoute(name, view, params) {
  const main = h("div", { class: "main" });

  mount(root, h("div", {}, [
    topbar(name),
    main,
  ]));

  try {
    await view(main, { api, params, navigate: (target, p) => { location.hash = `#/${target}${p ? `?${new URLSearchParams(p)}` : ""}`; }, rerender: () => renderRoute(name, view, params) });
  } catch (err) {
    main.appendChild(h("div", { class: "empty-state" }, `Error: ${err.message}`));
  }
}

router = createRouter({ ...VIEWS, default: "elements" }, renderRoute);
store.subscribe(() => router.render());
router.render();
// ?capture=1 (drift screenshot --route): skip SSE. An open EventSource
// counts as a pending fetch to headless Chrome's virtual clock, which never
// elapses --virtual-time-budget, so a route capture would never finish.
if (!new URLSearchParams(location.search).has("capture")) connectSSE(() => router.render());

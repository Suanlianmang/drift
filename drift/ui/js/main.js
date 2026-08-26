// main.js — bootstrap: nav, hash router, SSE live reload.

import { api } from "/ui/js/api.js";
import { h, mount } from "/ui/js/dom.js";
import { createRouter } from "/ui/js/router.js";
import { connectSSE } from "/ui/js/sse.js";
import { store } from "/ui/js/store.js";
import { compareBar, compareView } from "/ui/js/views/compare.js";
import { elementDetailView, elementsListView } from "/ui/js/views/elements.js";
import { entityListView } from "/ui/js/views/entities.js";

// Nav order per design decision: systems (elements, components) before
// screens, flows last.
const NAV = [
  { name: "elements", label: "Elements" },
  { name: "components", label: "Components" },
  { name: "screens", label: "Screens" },
  { name: "flows", label: "Flows" },
];

const VIEWS = {
  elements: elementsListView,
  element: elementDetailView,
  components: entityListView("component", "Components"),
  screens: entityListView("screen", "Screens"),
  flows: entityListView("flow", "Flows"),
  compare: compareView,
};

const root = document.getElementById("app");
let router;

function topbar(activeName) {
  return h("div", { class: "topbar" }, [
    h("nav", { class: "nav" }, NAV.map((item) =>
      h("a", { href: `#/${item.name}`, class: item.name === activeName ? "active" : "" }, item.label)
    )),
  ]);
}

async function renderRoute(name, view, params) {
  const main = h("div", { class: "main" });
  const activeTopName = name === "element" ? "elements" : (name === "compare" ? null : name);

  mount(root, h("div", {}, [
    topbar(activeTopName),
    main,
    compareBar((target) => router.navigate(target)),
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
connectSSE(() => router.render());

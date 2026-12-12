// main.js — bootstrap: top pill, hash router, SSE live reload.

import { api } from "/ui/js/api.js";
import { h, mount } from "/ui/js/dom.js";
import { installHints } from "/ui/js/hint.js";
import { createKeymap } from "/ui/js/keys.js";
import { createPill } from "/ui/js/pill.js";
import { createRouter } from "/ui/js/router.js";
import { connectSSE } from "/ui/js/sse.js";
import { store } from "/ui/js/store.js";
import { componentsView } from "/ui/js/views/components.js";
import { elementsListView } from "/ui/js/views/elements.js";
import { entityListView } from "/ui/js/views/entities.js";
import { entityDetailView } from "/ui/js/views/entity-detail.js";

// The old detail routes live on as redirects: a component and an element are lanes / tiles of their tab's one board.
const redirects = {
  component: (params) => `#/components?${new URLSearchParams({ focus: params.id ?? "" })}`,
  element: (params) => `#/elements?${new URLSearchParams({ key: params.key ?? "" })}`,
};
const redirectView = (name) => async (container, { params }) => location.replace(redirects[name](params));

const VIEWS = {
  elements: elementsListView,
  components: componentsView,
  screens: entityListView("screen", "Screens"),
  flows: entityListView("flow", "Flows"),
  component: redirectView("component"),
  element: redirectView("element"),
  screen: entityDetailView("screen", "Screen"),
  flow: entityDetailView("flow", "Flow"),
};

const root = document.getElementById("app");
let router;
// The current route's live handlers ({design, data, elements, dispose}), if its view returned any.
let current = null;
let pill = null;
installHints();
const keymap = createKeymap();
document.addEventListener("keydown", (e) => keymap.handle(e));

async function renderRoute(name, view, params) {
  current?.dispose?.();
  current = null;
  pill?.dispose();
  pill = createPill({ api, keymap, route: name, params });
  const main = h("div", { class: "main" });

  mount(root, h("div", { class: "page" }, [pill.el, main]));

  try {
    current = (await view(main, { api, params, keymap, navigate: (target, p) => { location.hash = `#/${target}${p ? `?${new URLSearchParams(p)}` : ""}`; }, rerender: () => renderRoute(name, view, params) })) || null;
  } catch (err) {
    current = null;
    main.appendChild(h("div", { class: "empty-state" }, `Error: ${err.message}`));
  }
}

// A view's live handler wins; without one, design/data reload the page and elements re-render.
function dispatchLive(msg) {
  const handler = current?.[msg.kind];
  if (handler) handler(msg.files);
  else if (msg.kind === "elements") router.render();
  else location.reload();
}

router = createRouter({ ...VIEWS, default: "elements" }, renderRoute);
store.subscribe(() => router.render());
router.render();
// ?capture=1 (drift screenshot --route): skip SSE. An open EventSource keeps
// the network busy, so the capture would wait out its whole idle timeout.
if (!new URLSearchParams(location.search).has("capture")) connectSSE(dispatchLive);

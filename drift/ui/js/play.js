// play.js — ui/play.html?flow=N[&type=NAME][&step=ID]: walk a flow in its real pages. The page
// fills the stage at its screen type's size (scaled down only when the window is smaller) and its
// links work: a click on /screen/<id> moves along the arrow to that screen, or to that screen's
// step elsewhere in the flow, or off the flow (the bar says so). The bar offers the arrows out of
// the current step that the page does not wire yet, the screen type, Back and Restart.

import { api } from "/ui/js/api.js";
import { h, mount } from "/ui/js/dom.js";
import { installHints } from "/ui/js/hint.js";
import { connectSSE } from "/ui/js/sse.js";

const SCREEN_PATH = /^\/screen\/(\d+)$/;
const params = new URLSearchParams(location.search);
const flowId = Number(params.get("flow"));
const root = document.getElementById("play");
installHints();

let flow = null;
let typeName = params.get("type");
// Where we are: {step: id} on the flow, or {screen: id} off it. trail: the places before, for Back.
let at = null;
const trail = [];
const iframe = h("iframe", { class: "play-frame", title: "page" });
const stage = h("div", { class: "play-stage" });
const bar = h("div", { class: "play-bar" });
mount(root, h("div", {}, [bar, stage]));

const lane = () => flow.lanes.find((l) => l.name === typeName) || flow.lanes[flow.lanes.length - 1];
const stepById = (id) => flow.steps.find((s) => s.id === id);
const firstStep = () => {
  const into = new Set(flow.edges.map((e) => e.to_step));
  return flow.steps.find((s) => !into.has(s.id)) || flow.steps[0];
};

function setUrl() {
  const q = new URLSearchParams({ flow: flowId, type: lane().name });
  if (at?.step) q.set("step", at.step);
  history.replaceState(null, "", `?${q}`);
}

// ---- moving -------------------------------------------------------------------------
function go(next, { push = true } = {}) {
  if (push && at) trail.push(at);
  at = next;
  setUrl();
  render();
}

// A link to screen `screenId` was followed from the current place.
function follow(screenId) {
  if (at?.step) {
    const edge = flow.edges.find((e) => e.from_step === at.step && stepById(e.to_step).screen_id === screenId);
    if (edge) return go({ step: edge.to_step });
  }
  const step = flow.steps.find((s) => s.screen_id === screenId);
  go(step ? { step: step.id } : { screen: screenId });
}

// The page's own links: clicks on /screen/<id> anchors are taken over; anything else that lands on
// /screen/<id> (a script setting location) is caught when it loads.
function hookPage() {
  let loc;
  try {
    loc = iframe.contentWindow.location;
  } catch (_err) {
    return;
  }
  const m = SCREEN_PATH.exec(loc.pathname);
  const here = at?.step ? stepById(at.step)?.screen_id : at?.screen;
  if (m && Number(m[1]) !== here) return follow(Number(m[1]));
  iframe.contentDocument?.addEventListener("click", (e) => {
    const a = e.target.closest?.("a[href]");
    const path = a ? new URL(a.href, loc.href).pathname : "";
    const hit = SCREEN_PATH.exec(path);
    if (!hit) return;
    e.preventDefault();
    follow(Number(hit[1]));
  }, true);
}
iframe.addEventListener("load", hookPage);

// ---- drawing --------------------------------------------------------------------------
function fitFrame() {
  const l = lane();
  const box = stage.getBoundingClientRect();
  const s = Math.min(1, (box.width - 32) / l.width, (box.height - 32) / l.height);
  Object.assign(iframe.style, { width: `${l.width}px`, height: `${l.height}px` });
  iframe.style.setProperty("--s", s);
}

function showPage() {
  const l = lane();
  if (at.step) {
    const step = stepById(at.step);
    const file = step.files[String(l.type_id)];
    if (!file) {
      stage.replaceChildren(h("div", { class: "play-missing" }, [h("b", {}, `${step.name}: no ${l.name} variant`), h("span", {}, step.na.includes(l.type_id) ? "N/A for this screen type" : `missing ${l.width} × ${l.height}`)]));
      return;
    }
    const src = `/design/${file}`;
    if (iframe.getAttribute("src") !== src) iframe.setAttribute("src", src);
  } else {
    const src = `/screen/${at.screen}?type=${encodeURIComponent(l.name)}`;
    if (iframe.getAttribute("src") !== src) iframe.setAttribute("src", src);
  }
  if (iframe.parentNode !== stage) stage.replaceChildren(iframe);
  fitFrame();
}

function renderBar() {
  const n = at.step ? flow.steps.findIndex((s) => s.id === at.step) : -1;
  const step = at.step ? stepById(at.step) : null;
  const seen = new Set(trail.filter((p) => p.step).map((p) => p.step));
  const dots = h("span", { class: "play-dots" }, flow.steps.map((s) => h("i", { class: s.id === at.step ? "now" : seen.has(s.id) ? "done" : "" })));
  const where = step
    ? h("span", {}, `${n + 1} · ${step.name}`)
    : h("span", { class: "play-off" }, `off flow · ${flow.screenNames.get(at.screen) || `screen #${at.screen}`}`);
  const t = String(lane().type_id);
  const unwired = step ? flow.edges.filter((e) => e.from_step === step.id && e.wired[t] !== true) : [];
  const next = unwired.map((e) => h("button", { type: "button", class: "play-next", onclick: () => go({ step: e.to_step }) }, [
    `${e.label ? `${e.label} → ` : "→ "}${stepById(e.to_step).name} `, h("span", { class: "play-dim" }, "(not wired)"),
  ]));
  const seg = flow.lanes.length > 1 ? h("span", { class: "play-seg" }, flow.lanes.map((l) => h("button", {
    type: "button", class: l.name === lane().name ? "on" : "", onclick: () => { typeName = l.name; setUrl(); render(); },
  }, l.name))) : null;
  bar.replaceChildren(
    h("b", {}, flow.name), dots, where, h("span", { class: "play-grow" }), ...next, seg,
    h("button", { type: "button", class: "play-btn", disabled: !trail.length, onclick: () => go(trail.pop(), { push: false }) }, "↩ Back"),
    h("button", { type: "button", class: "play-btn", onclick: () => { trail.length = 0; go({ step: firstStep().id }, { push: false }); } }, "⟲ Restart"),
  );
}

function render() {
  document.title = `drift — play ${flow.name}`;
  renderBar();
  showPage();
}

async function load() {
  const [next, screens] = await Promise.all([api.getEntity("flow", flowId), api.listScreens()]);
  next.screenNames = new Map(screens.map((s) => [s.id, s.name]));
  flow = next;
}

async function start() {
  if (!flowId) return mount(root, h("p", { class: "play-missing" }, "No flow given."));
  await load();
  if (!flow.steps.length) return mount(root, h("div", { class: "play-missing" }, [h("b", {}, flow.name), "This flow has no steps yet."]));
  const want = Number(params.get("step"));
  at = { step: stepById(want) ? want : firstStep().id };
  setUrl();
  render();
}

window.addEventListener("resize", () => flow && fitFrame());
connectSSE(async (msg) => {
  if (!flow) return;
  if (msg.kind === "data" || msg.kind === "design") {
    await load();
    if (at.step && !stepById(at.step)) at = { step: firstStep().id };
    if (msg.kind === "design") iframe.contentWindow?.location.reload();
    render();
  }
});
start().catch((err) => mount(root, h("p", { class: "play-missing" }, `Error: ${err.message}`)));

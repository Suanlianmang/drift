// hint.js — one delegated hover/focus hint (tooltip) for every element carrying `data-tip`.
// `data-tip="Label"`, optional `data-key="F"` (space-separated keys, one chip each) and
// `data-tip-place="above"` for controls that sit low on the screen.

const SHOW_DELAY_MS = 400;
const WARM_WINDOW_MS = 300;
const GAP_PX = 8;
const MARGIN_PX = 8;
const REMOVAL_POLL_MS = 200;

export function installHints(doc = document) {
  const win = doc.defaultView;
  const tip = doc.createElement("div");
  tip.className = "hint";
  tip.setAttribute("role", "tooltip");
  doc.body.appendChild(tip);

  let target = null;
  let timer = 0;
  let poll = 0;
  let hiddenAt = -Infinity;

  const hinted = (node) => (node instanceof win.Element ? node.closest("[data-tip]") : null);

  function fill(el) {
    tip.replaceChildren(doc.createTextNode(el.dataset.tip));
    const keys = (el.dataset.key || "").split(" ").filter(Boolean);
    for (const key of keys) {
      const chip = doc.createElement("kbd");
      chip.textContent = key;
      tip.appendChild(chip);
    }
  }

  function place(el) {
    const box = el.getBoundingClientRect();
    const own = tip.getBoundingClientRect();
    const roomBelow = win.innerHeight - box.bottom - GAP_PX - MARGIN_PX;
    const roomAbove = box.top - GAP_PX - MARGIN_PX;
    const wantAbove = el.dataset.tipPlace === "above";
    const above = wantAbove ? roomAbove >= own.height || roomBelow < own.height : roomBelow < own.height && roomAbove > roomBelow;
    const top = above ? box.top - GAP_PX - own.height : box.bottom + GAP_PX;
    const centered = box.left + box.width / 2 - own.width / 2;
    const left = Math.max(MARGIN_PX, Math.min(centered, win.innerWidth - own.width - MARGIN_PX));
    tip.style.top = `${Math.round(top)}px`;
    tip.style.left = `${Math.round(left)}px`;
    tip.dataset.side = above ? "above" : "below";
  }

  function show(el) {
    if (!el.isConnected) return;
    target = el;
    fill(el);
    place(el);
    tip.classList.add("on");
    win.clearInterval(poll);
    poll = win.setInterval(() => { if (!target || !target.isConnected) hide(); }, REMOVAL_POLL_MS);
  }

  function hide() {
    win.clearTimeout(timer);
    win.clearInterval(poll);
    timer = 0;
    poll = 0;
    if (target) hiddenAt = win.performance.now();
    target = null;
    tip.classList.remove("on");
  }

  function schedule(el, immediate) {
    if (el === target) return;
    win.clearTimeout(timer);
    const warm = target !== null || win.performance.now() - hiddenAt < WARM_WINDOW_MS;
    if (immediate || warm) {
      show(el);
    } else {
      timer = win.setTimeout(() => show(el), SHOW_DELAY_MS);
    }
  }

  doc.addEventListener("pointerover", (e) => {
    if (e.pointerType === "touch") return;
    const el = hinted(e.target);
    if (el) schedule(el, false);
  });
  doc.addEventListener("pointerout", (e) => {
    const el = hinted(e.target);
    if (!el || el.contains(e.relatedTarget)) return;
    if (el === target || timer) hide();
  });
  doc.addEventListener("focusin", (e) => {
    const el = hinted(e.target);
    if (el && el.matches(":focus-visible")) schedule(el, true);
  });
  doc.addEventListener("focusout", (e) => { if (hinted(e.target)) hide(); });
  doc.addEventListener("pointerdown", hide, true);
  doc.addEventListener("click", hide, true);
  doc.addEventListener("scroll", hide, true);
  doc.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); }, true);
}

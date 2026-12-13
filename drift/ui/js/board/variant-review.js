// board/variant-review.js — review sections of a component variant's sheet (components board):
// States (the variant at rest, hovered, focused, pressed and disabled, side by side), Widths (its
// page at a few container widths) and Differences (what it changes against the chosen variant).
// The previews are small inert renders of the design file; nothing here does I/O beyond loading
// those pages, and nothing is saved. preview() is shared with the Elements sheet (Used in).

import { h } from "/ui/js/dom.js";
import { contentBox } from "/ui/js/board/content-box.js";
import { FRAME_W } from "/ui/js/board/layout.js";
import { sheetSection } from "/ui/js/board/inspector-parts.js";

// The sheet body's inner width (420px sheet less 2 x 24px padding).
const SHEET_W = 372;
const STATE_W = 172; // two state previews to a row
const WIDTHS = [320, 600, 960];
// Room kept around a cropped preview, so focus rings and shadows outside the content box show.
const CROP_PAD = 10;

// ---- preview ------------------------------------------------------------------------------
// The page at `pageWidth`, then prep(doc), then cropped to its content box (crop) or shown whole,
// scaled down to fit `maxWidth`. Returns {el, iframe, measure} (measure lays it out again, after a
// style change). onLoad(preview) runs on every load, after prep.
export function preview({ file, label, pageWidth = FRAME_W, crop = true, maxWidth, prep = null, onLoad = null }) {
  const iframe = h("iframe", { src: `/design/${file}`, tabIndex: -1, inert: "", title: `${file} · ${label}` });
  iframe.style.width = `${pageWidth}px`;
  const shot = h("div", { class: "pv-shot" }, iframe);
  const note = h("span", { class: "pv-note" });
  const el = h("figure", { class: "pv" }, [shot, h("figcaption", {}, [h("span", {}, label), note])]);
  const self = { el, iframe, measure };

  function measure() {
    const d = iframe.contentDocument;
    if (!d || !d.body) return;
    iframe.style.height = "1px"; // so the page's height is its content's, not the iframe's
    const page = Math.max(d.documentElement.scrollHeight, 1);
    iframe.style.height = `${page}px`;
    const box = crop ? contentBox(d) : null;
    if (crop && !box) return;
    const r = crop
      ? { x: box.x - CROP_PAD, y: box.y - CROP_PAD, w: box.w + 2 * CROP_PAD, h: box.h + 2 * CROP_PAD }
      : { x: 0, y: 0, w: pageWidth, h: page };
    const s = Math.min(1, maxWidth / r.w);
    shot.style.width = `${Math.ceil(r.w * s)}px`;
    shot.style.height = `${Math.ceil(r.h * s)}px`;
    iframe.style.transform = `scale(${s}) translate(${-r.x}px, ${-r.y}px)`;
  }

  iframe.addEventListener("load", () => {
    const d = iframe.contentDocument;
    if (!d) return;
    const text = prep ? prep(d) : null;
    note.textContent = text || "";
    onLoad?.(self);
    measure();
  });
  return self;
}

// ---- states -------------------------------------------------------------------------------
const STATES = [
  ["Rest", null],
  ["Hover", "hover"],
  ["Focus", "focus"],
  ["Pressed", "active"],
  ["Disabled", "disabled"],
];

const PSEUDO = {
  hover: /:hover(?![\w-])/g,
  focus: /:focus(?:-visible|-within)?(?![\w-])/g,
  active: /:active(?![\w-])/g,
};

// Every style rule of the page, nested rules (@media, @supports) included.
function styleRules(doc) {
  const out = [];
  const walk = (rules) => {
    for (const r of rules) {
      if (r.selectorText !== undefined) out.push(r);
      else if (r.cssRules) walk(r.cssRules);
    }
  };
  for (const sheet of doc.styleSheets) {
    try {
      walk(sheet.cssRules);
    } catch (_err) {
      // A cross-origin sheet: its rules cannot be read.
    }
  }
  return out;
}

// Make the page look as it does in `state`. A pseudo-class cannot be set from script, so each rule
// that uses it is copied with a class in its place and every element gets that class. Disabled sets
// the disabled attribute on form controls. Returns a note for the caption when the page has no style
// for the state, else null.
function forceState(doc, state) {
  if (state === "disabled") {
    const controls = doc.querySelectorAll("button, input, select, textarea, fieldset");
    for (const el of controls) el.disabled = true;
    for (const el of doc.querySelectorAll("a, [role=button]")) el.setAttribute("aria-disabled", "true");
    return controls.length ? null : "no control";
  }
  const cls = `drift-state-${state}`;
  const uses = new RegExp(PSEUDO[state].source); // not global: test() keeps no state
  const copies = styleRules(doc)
    .filter((r) => uses.test(r.selectorText))
    .map((r) => `${r.selectorText.replace(PSEUDO[state], `.${cls}`)} { ${r.style.cssText} }`);
  if (!copies.length) return "no style";
  const style = doc.createElement("style");
  style.textContent = copies.join("\n");
  doc.head.appendChild(style);
  for (const el of [doc.documentElement, ...doc.querySelectorAll("*")]) el.classList.add(cls);
  return null;
}

export function statesSection(file, { onLoad }) {
  const previews = STATES.map(([label, state]) => preview({
    file, label, maxWidth: STATE_W, onLoad,
    prep: state ? (doc) => forceState(doc, state) : null,
  }));
  return { previews, el: sheetSection("States", h("div", { class: "pv-grid" }, previews.map((p) => p.el))) };
}

// ---- widths -------------------------------------------------------------------------------
export function widthsSection(file, { onLoad }) {
  const previews = WIDTHS.map((w) => preview({ file, label: `${w} px`, pageWidth: w, crop: false, maxWidth: SHEET_W, onLoad }));
  return { previews, el: sheetSection("Widths", h("div", { class: "pv-stack" }, previews.map((p) => p.el))) };
}

// ---- differences ----------------------------------------------------------------------------
// The computed properties compared, element by element. Sizes are left out: they follow from these.
const PROPS = [
  "color", "background-color", "background-image", "border", "border-radius", "box-shadow", "padding", "margin",
  "gap", "font-family", "font-size", "font-weight", "line-height", "letter-spacing", "text-transform", "opacity",
];

// The element's data-drift key when it has one (the key already names its role), else tag.class.
function describe(el) {
  const key = el.getAttribute("data-drift");
  if (key) return key;
  const cls = el.classList[0];
  return `${el.tagName.toLowerCase()}${cls ? `.${cls}` : ""}`;
}

// The loaded design page of a board frame, or null while it loads (or if the frame holds something else).
export function loadedPage(frame) {
  const doc = frame?.iframe?.contentDocument;
  return doc && doc.readyState === "complete" && doc.URL.includes("/design/") ? doc : null;
}

// What `doc` changes against `base`: [{what, prop, from, to}], element by element in page order while
// the markup matches, then a note if it stops matching. null if either page is not loaded.
export function differences(base, doc) {
  if (!base?.body || !doc?.body) return null;
  const a = [base.body, ...base.body.querySelectorAll("*")];
  const b = [doc.body, ...doc.body.querySelectorAll("*")];
  const rows = [];
  let note = null;
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    if (!a[i] || !b[i] || a[i].tagName !== b[i].tagName) {
      note = `The markup differs from here: ${a.length} elements against ${b.length}.`;
      break;
    }
    const sa = base.defaultView.getComputedStyle(a[i]);
    const sb = doc.defaultView.getComputedStyle(b[i]);
    for (const prop of PROPS) {
      const from = sa.getPropertyValue(prop);
      const to = sb.getPropertyValue(prop);
      if (from !== to) rows.push({ what: describe(b[i]), prop, from, to });
    }
    if (a[i].children.length === 0 && a[i].textContent.trim() !== b[i].textContent.trim()) {
      rows.push({ what: describe(b[i]), prop: "text", from: a[i].textContent.trim(), to: b[i].textContent.trim() });
    }
  }
  return { rows, note };
}

// `against` is the chosen variant's caption; `diff` from differences(), or null while loading.
export function differencesSection(against, diff) {
  const title = `Differences from ${against}`;
  if (!diff) return sheetSection(title, h("div", { class: "card-meta" }, "Loading…"));
  const { rows, note } = diff;
  const body = rows.map((r) => h("div", { class: "diff-row" }, [
    h("span", { class: "diff-what" }, `${r.what} · ${r.prop}`),
    h("span", { class: "diff-vals" }, [h("s", {}, r.from), " → ", h("b", {}, r.to)]),
  ]));
  if (!rows.length && !note) body.push(h("div", { class: "card-meta" }, "Looks the same."));
  if (note) body.push(h("div", { class: "card-meta" }, note));
  return sheetSection(rows.length ? `${title} · ${rows.length}` : title, ...body);
}

// dom.js — tiny hyperscript helper. h(tag, props, children) -> Element.
// No framework, no virtual DOM diffing: views re-render their whole subtree
// on state change, which is fine at this project's scale.

export function h(tag, props, children) {
  const el = document.createElement(tag);

  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value == null || value === false) continue;
      if (key === "class") {
        el.className = value;
      } else if (key.startsWith("on") && typeof value === "function") {
        el.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (key === "style" && typeof value === "object") {
        Object.assign(el.style, value);
      } else if (key in el) {
        el[key] = value;
      } else {
        el.setAttribute(key, value);
      }
    }
  }

  const kids = Array.isArray(children) ? children : (children != null ? [children] : []);
  for (const kid of kids) {
    if (kid == null || kid === false) continue;
    el.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }

  return el;
}

export function mount(root, node) {
  root.replaceChildren(node);
}

// Reference viewport width a thumbnail iframe renders its page at before
// being scaled down to fit its container. Keep in sync with
// components.css's `.card-preview iframe` width rule.
const PREVIEW_REFERENCE_WIDTH = 480;

// Height the iframe renders at before its real content height is known, and
// doubles as the assumed viewport for `min-height: 100vh` pages (e.g.
// login.html): their 100vh resolves against whatever height the iframe has
// *at that moment*, so this is effectively "how tall a viewport those pages
// are designed to fill." 900 was the project's original assumption (see
// components.css) and stays generous enough that no seeded design's
// content-driven height (~400-550px in practice) gets clamped by it —
// content-driven pages report their own real, shorter height regardless of
// this number (see measureContentHeight's use of body.scrollHeight below).
const PREVIEW_MEASURE_HEIGHT = 900;

// Mounts an iframe that renders its src at a fixed reference width (see
// above) and is scaled down with a CSS transform (driven by the
// `--preview-scale` custom property, see .card-preview iframe) to fit
// whatever box its container actually ends up at. Height is not blindly
// assumed: the iframe first loads at PREVIEW_MEASURE_HEIGHT, then once
// loaded we read the page's real content height (body.scrollHeight) and use
// that to set the iframe's own height (so its internal layout is correct).
// Scale is width-only — rect.width / PREVIEW_REFERENCE_WIDTH — so the card
// is always fully filled horizontally. Content taller than the container's
// 4:3 box is intentionally cropped at the bottom by `.card-preview`'s
// overflow:hidden rather than shrunk to fit; `transform-origin: top left`
// (in CSS) keeps the top of the page visible. Deliberate tradeoff: chosen
// over a prior "contain" fit that avoided cropping but left large empty
// margins for the typical (taller-than-4:3) page. Caller must place the
// returned element inside a positioned container (`.card-preview` already
// is) whose box should drive the scale.
export function previewIframe(props) {
  const iframe = h("iframe", { ...props, tabIndex: -1 });
  iframe.style.height = `${PREVIEW_MEASURE_HEIGHT}px`;

  // Real content height in CSS px, filled in once by measureContentHeight
  // after the iframe's page loads. Null until then — scaleToFit falls back
  // to the measurement height so nothing crops before the real number is
  // known. Cached here (not re-read on every scaleToFit call) so a resize
  // doesn't re-trigger a contentDocument reflow.
  let measuredHeight = null;

  function scaleToFit() {
    const container = iframe.parentElement;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    if (rect.width <= 0) return;
    iframe.style.setProperty("--preview-scale", rect.width / PREVIEW_REFERENCE_WIDTH);
  }

  function measureContentHeight() {
    const doc = iframe.contentDocument;
    if (!doc) return;
    // documentElement.scrollHeight is NOT usable here: per spec, the root
    // element's scrollHeight is always at least the viewport's clientHeight
    // — i.e. it always reports back (at minimum) the iframe's own forced
    // height, regardless of how short the actual content is. body.scrollHeight
    // is the one that reflects real content height for content-driven pages,
    // while still correctly reporting a full-viewport height for pages that
    // deliberately stretch to it (e.g. login.html's `body { min-height:
    // 100vh }`, verified to report 900 there vs. ~400-550 for content-driven
    // pages at this same reference height).
    const height = doc.body ? doc.body.scrollHeight : doc.documentElement.scrollHeight;
    if (height <= 0) return;
    measuredHeight = height;
    iframe.style.height = `${measuredHeight}px`;
    scaleToFit();
  }

  iframe.addEventListener("load", measureContentHeight);
  // Mount is synchronous but layout of the container (grid column width)
  // only settles after the browser's next paint — scale once more on the
  // next frame so the size is right even before the iframe's own load
  // event fires.
  requestAnimationFrame(scaleToFit);

  return iframe;
}

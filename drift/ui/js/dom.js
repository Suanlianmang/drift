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

// Reference viewport size a thumbnail iframe renders its page at before
// being scaled down to fit its container. Keep in sync with
// components.css's `.card-preview iframe` width/height rule.
const PREVIEW_REFERENCE_WIDTH = 480;
const PREVIEW_REFERENCE_HEIGHT = 900;

// Mounts an iframe that always renders its src at the reference size above,
// then shrinks the whole thing with a CSS transform (driven by the
// `--preview-scale` custom property, see .card-preview iframe) to fit
// whatever box its container actually ends up at. Scale is the smaller of
// the width-ratio and height-ratio ("contain" fit) so the entire reference
// canvas is always visible — never cropped by the container's
// overflow:hidden, even for content (e.g. vertically-centered layouts) that
// sits below the top of the canvas. Caller must place the returned element
// inside a positioned container (`.card-preview` already is) whose box
// should drive the scale.
export function previewIframe(props) {
  const iframe = h("iframe", { ...props, tabIndex: -1 });

  function scaleToFit() {
    const container = iframe.parentElement;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const scale = Math.min(
      rect.width / PREVIEW_REFERENCE_WIDTH,
      rect.height / PREVIEW_REFERENCE_HEIGHT,
    );
    iframe.style.setProperty("--preview-scale", scale);
  }

  iframe.addEventListener("load", scaleToFit);
  // Mount is synchronous but layout of the container (grid column width)
  // only settles after the browser's next paint — scale once more on the
  // next frame so the size is right even before the iframe's own load
  // event fires.
  requestAnimationFrame(scaleToFit);

  return iframe;
}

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

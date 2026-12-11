// board/element-sample.js — a small DOM picture of an element's params (no
// iframe). Every param is also a custom property on the root, so a live edit
// is one setProperty away.

import { h } from "/ui/js/dom.js";
import { isColour, isLength } from "/ui/js/elements-model.js";

const first = (params, ...names) => names.map((n) => params[n]).find((v) => v !== undefined);
const firstEnding = (params, re) => Object.entries(params).find(([name]) => re.test(name))?.[1];

function body(params, kind) {
  if (kind === "colour") {
    return Object.entries(params).filter(([, v]) => isColour(v)).map(([name, v]) => {
      const chip = h("span", { class: "sample-chip", title: name });
      chip.style.background = v;
      return chip;
    });
  }
  if (kind === "type") {
    const aa = h("span", { class: "sample-aa" }, "Aa");
    const styles = {
      fontSize: first(params, "size", "font-size"),
      fontWeight: first(params, "weight", "font-weight"),
      lineHeight: first(params, "lh", "line-height"),
      fontFamily: first(params, "family", "font-family"),
    };
    for (const [k, v] of Object.entries(styles)) if (v !== undefined) aa.style[k] = v;
    return [aa];
  }
  if (kind === "space") {
    const gap = Object.values(params).find(isLength) || "0";
    const row = h("span", { class: "sample-boxes" }, [h("i"), h("i"), h("i")]);
    row.style.gap = gap;
    return [row];
  }
  if (kind === "motion") {
    const box = h("span", { class: "sample-motion" });
    const d = firstEnding(params, /duration$/);
    const e = firstEnding(params, /(ease|easing)$/);
    if (d !== undefined) box.style.setProperty("--d", d);
    if (e !== undefined) box.style.setProperty("--e", e);
    return [box];
  }
  return Object.entries(params).slice(0, 4).map(([name, v]) => h("span", { class: "sample-row" }, `${name} ${v}`));
}

export function elementSample(el, kind) {
  const root = h("div", { class: `element-sample sample-${kind}` }, body(el.params, kind));
  for (const [name, value] of Object.entries(el.params)) root.style.setProperty(`--${name}`, value);
  return root;
}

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
      const chip = h("span", { class: "sample-chip", "data-tip": `${name} ${v}` });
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
    const box = h("span", { class: "sample-box" });
    const d = firstEnding(params, /duration$/);
    const e = firstEnding(params, /(ease|easing)$/);
    if (d !== undefined) box.style.setProperty("--d", d);
    if (e !== undefined) box.style.setProperty("--e", e);
    return [box];
  }
  return [];
}

// What a mixed element (colours and sizes together, kind "other") looks like: a specimen box with
// its params applied by name (bg -> background, fg -> colour, radius, pad, border, shadow, type),
// labelled with its role. Null when no param name maps to a property: then the raw rows show.
const SPECIMEN = [
  ["background", /^(bg|background|surface|fill)$/],
  ["color", /^(fg|color|colour|text|ink)$/],
  ["borderRadius", /^(radius|corner|rounded)$/],
  ["padding", /^(pad|padding|inset)$/],
  ["border", /^border$/],
  ["borderColor", /^(border-color|stroke|outline)$/],
  ["boxShadow", /^(shadow|elevation)$/],
  ["fontSize", /^(size|font-size)$/],
  ["fontWeight", /^(weight|font-weight)$/],
  ["fontFamily", /^(family|font-family)$/],
];

function specimen(params, role) {
  const box = h("span", { class: "sample-specimen" }, role ? role[0].toUpperCase() + role.slice(1) : "Aa");
  let mapped = 0;
  for (const [prop, re] of SPECIMEN) {
    const value = Object.entries(params).find(([name]) => re.test(name))?.[1];
    if (value === undefined) continue;
    box.style[prop] = value;
    mapped += 1;
  }
  if (params.border === undefined && Object.keys(params).some((n) => /^(border-color|stroke|outline)$/.test(n))) box.style.borderStyle = "solid";
  // A background with no text colour of its own: dark or light text, whichever reads on it.
  if (box.style.background && !box.style.color) box.style.color = readableOn(box.style.background);
  return mapped ? box : null;
}

// "#111" on a light colour, "#fff" on a dark one; the page text colour when the value is not a plain colour.
function readableOn(value) {
  const ctx = document.createElement("canvas").getContext("2d");
  ctx.fillStyle = "#010203";
  ctx.fillStyle = value;
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(ctx.fillStyle);
  if (!m || ctx.fillStyle === "#010203") return "";
  const [r, g, b] = m.slice(1).map((x) => parseInt(x, 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.55 ? "#111" : "#fff";
}

const rows = (params) => Object.entries(params).slice(0, 4).map(([name, v]) => h("span", { class: "sample-row" }, `${name} ${v}`));

// A kind picture can come out empty: no params at all (every identity `drift
// scan` creates), or a colour-role element with no literal colour value (a
// var(), a keyword). Fall back to the raw rows, then to a note, so a tile is
// never blank.
function nonEmpty(nodes, params) {
  if (nodes.length) return nodes;
  const fallback = rows(params);
  return fallback.length ? fallback : [h("span", { class: "sample-row" }, "no params set")];
}

// True when the sample has no picture for these params and prints them as raw rows instead.
export function printsParams(el, kind) {
  if (!Object.keys(el.params).length) return false;
  if (kind === "other" && specimen(el.params, el.role)) return false;
  return !body(el.params, kind).length;
}

export function elementSample(el, kind) {
  const special = kind === "other" ? specimen(el.params, el.role) : null;
  const nodes = special ? [special] : nonEmpty(body(el.params, kind), el.params);
  const rowsOnly = !special && printsParams(el, kind);
  const root = h("div", { class: `element-sample sample-${special ? "specimen" : kind}${rowsOnly ? " sample-rows" : ""}` }, nodes);
  for (const [name, value] of Object.entries(el.params)) root.style.setProperty(`--${name}`, value);
  return root;
}

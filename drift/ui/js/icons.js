// icons.js — the 16px line icons of the pill, the board captions and the side sheet.
// Strokes come from CSS (stroke: currentColor), so each icon takes its text colour.

const SVG_NS = "http://www.w3.org/2000/svg";

// icon(["path", {d: "..."}], ["circle", {cx, cy, r}], ...) -> <svg viewBox="0 0 16 16">
export function icon(...shapes) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  for (const [tag, attrs] of shapes) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    svg.appendChild(node);
  }
  return svg;
}

export const infoIcon = () => icon(["circle", { cx: 8, cy: 8, r: 6 }], ["path", { d: "M8 7.2v3.6M8 5.1v.1" }]);
export const enterIcon = () => icon(["path", { d: "M9.5 2.5h4v4M13.5 2.5l-5 5M6.5 13.5h-4v-4M2.5 13.5l5-5" }]);
export const externalIcon = () => icon(["path", { d: "M9 3h4v4M13 3 7.5 8.5M11.5 9.5v2.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5.5a1 1 0 0 1 1-1h2.5" }]);
export const closeIcon = () => icon(["path", { d: "M4 4l8 8M12 4l-8 8" }]);
export const dotsIcon = () => icon(["circle", { cx: 3.5, cy: 8, r: 0.6 }], ["circle", { cx: 8, cy: 8, r: 0.6 }], ["circle", { cx: 12.5, cy: 8, r: 0.6 }]);

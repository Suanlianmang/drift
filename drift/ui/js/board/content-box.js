// board/content-box.js — where a design page's visible content sits: the union
// of the boxes of everything under <body>. Components render in a full page
// (padding, background), so tiles and frames crop to this box instead.

// {x, y, w, h} in page px (scroll included), or null if nothing visible is laid out.
export function contentBox(doc) {
  if (!doc || !doc.body || !doc.defaultView) return null;
  const win = doc.defaultView;
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const el of doc.body.querySelectorAll("*")) {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) continue;
    const style = win.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") continue;
    x0 = Math.min(x0, r.left);
    y0 = Math.min(y0, r.top);
    x1 = Math.max(x1, r.right);
    y1 = Math.max(y1, r.bottom);
  }
  if (!Number.isFinite(x0)) return null;
  const x = Math.floor(x0 + win.scrollX);
  const y = Math.floor(y0 + win.scrollY);
  return { x, y, w: Math.ceil(x1 + win.scrollX) - x, h: Math.ceil(y1 + win.scrollY) - y };
}

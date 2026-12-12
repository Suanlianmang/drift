// board/tiles.js — a tile for the canvas: thumbnail, caption, meta line and an
// optional overflow button. Used by the tab boards and (t-041) the elements board.

import { h } from "/ui/js/dom.js";
import { dotsIcon } from "/ui/js/icons.js";
import { contentBox } from "/ui/js/board/content-box.js";

const THUMB_W = 320;
const THUMB_H = 200; // the grid slot (gridLayout defaults)
const PAGE_W = 1440;
const PAGE_H = 900;

// fit: crop the thumbnail to the page's content (components) instead of the whole page.
export function entityThumb(file, { fit = false } = {}) {
  if (!file) return h("div", { class: "tile-none" }, "no variant");
  const iframe = h("iframe", { src: `/design/${file}`, loading: "lazy", tabIndex: -1, title: file });
  iframe.style.width = `${PAGE_W}px`;
  iframe.style.height = `${PAGE_H}px`;
  iframe.style.transform = `scale(${THUMB_W / PAGE_W})`;
  if (fit) iframe.addEventListener("load", () => fitThumb(iframe));
  return iframe;
}

// Scale the content box down to fit the slot (never up), shrink the shot box and
// meta line to it. A null box keeps the whole-page look.
function fitThumb(iframe) {
  const shot = iframe.closest(".tile-shot");
  const tile = iframe.closest(".board-tile");
  if (!shot || !tile) return;
  let box = null;
  try {
    box = contentBox(iframe.contentDocument);
  } catch (_err) {
    box = null;
  }
  if (!box) {
    shot.classList.remove("fit");
    tile.classList.remove("fit");
    iframe.style.height = `${PAGE_H}px`;
    iframe.style.transform = `scale(${THUMB_W / PAGE_W})`;
    return;
  }
  const s = Math.min(1, THUMB_W / box.w, THUMB_H / box.h);
  const shotW = box.w * s;
  const shotH = box.h * s;
  iframe.style.height = `${Math.max(PAGE_H, box.y + box.h)}px`;
  iframe.style.transform = `scale(${s}) translate(${-box.x}px, ${-box.y}px)`;
  shot.style.width = `${shotW}px`;
  shot.style.height = `${shotH}px`;
  tile.style.setProperty("--fit-h", `${shotH}px`);
  shot.classList.add("fit");
  tile.classList.add("fit");
}

function captionNodes({ title, status, needsReview }) {
  return [
    h("b", {}, title),
    status ? h("span", { class: `st status-${status}` }, status) : null,
    needsReview ? h("span", { class: "rv" }, "needs review") : null,
  ];
}

// `update({title, status, needsReview, meta})` patches the text in place (keyed
// live updates must not rebuild the thumbnail iframe).
export function createTile({ id, title, status, needsReview, meta, thumb, onMore, data = {} }) {
  const cap = h("div", { class: "tile-cap" }, captionNodes({ title, status, needsReview }));
  const metaEl = h("div", { class: "tile-meta" }, meta);
  const more = onMore
    ? h("button", { type: "button", class: "tile-more", "aria-label": "More actions", "data-tip": "More actions", "data-canvas-ignore": "", onclick: () => onMore(more) }, dotsIcon())
    : null;
  const el = h("div", { class: "board-tile board-item", "data-id": id }, [cap, more, h("div", { class: "tile-shot" }, thumb), metaEl]);
  for (const [key, value] of Object.entries(data)) el.dataset[key] = value;

  return {
    id, el,
    update(next) {
      cap.replaceChildren(...captionNodes(next).filter(Boolean));
      metaEl.textContent = next.meta;
    },
  };
}

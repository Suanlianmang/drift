// board/tiles.js — a tile for the canvas: thumbnail, caption, meta line and an
// optional overflow button. Used by the tab boards and (t-041) the elements board.

import { h } from "/ui/js/dom.js";
import { dotsIcon } from "/ui/js/icons.js";

const THUMB_W = 320;
const PAGE_W = 1440;
const PAGE_H = 900;

export function entityThumb(file, none = "no variant") {
  if (!file) return h("div", { class: "tile-none" }, none);
  const iframe = h("iframe", { src: `/design/${file}`, loading: "lazy", tabIndex: -1, title: file });
  iframe.style.width = `${PAGE_W}px`;
  iframe.style.height = `${PAGE_H}px`;
  iframe.style.transform = `scale(${THUMB_W / PAGE_W})`;
  return iframe;
}

// The one way a status (exploring, approved, proposed, drifted…) is shown: a coloured dot and the word.
export const statusMark = (status) => h("span", { class: `st status-${status}` }, status);

function captionNodes({ title, status, needsReview }) {
  return [
    h("b", {}, title),
    status ? statusMark(status) : null,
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

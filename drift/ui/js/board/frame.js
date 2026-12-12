// board/frame.js — one inert design frame (an iframe of /design/<file>) for the
// canvas. The owner supplies `rect` (where it sits) and gets onMeasured() once
// the page's real height is known.

import { h } from "/ui/js/dom.js";
import { FRAME_W, MIN_H, START_H } from "/ui/js/board/layout.js";

// width/height: the frame's width and starting height. Unless `fixed`, the
// frame then grows to the page's content height. fixed: the frame stays exactly
// width x height and taller content scrolls inside it (screen types, d-081).
// empty marks the inert stub of a screen type without a variant (d-076).
export function createFrame({
  id, file, caption, onMeasured, width = FRAME_W, height = START_H, emptyText = "no variant", empty = false,
  fixed = false,
}) {
  // The empty frame of a screen type has no caption: its note says it all (d-080).
  const cap = caption === null ? null : h("div", { class: "board-caption" }, caption);
  if (!file) {
    const cls = `board-frame board-frame-none board-item${empty ? " board-frame-empty" : ""}`;
    const el = h("div", { class: cls }, [
      cap,
      h("div", { class: "board-shot" }, h("div", { class: "frame-none" }, emptyText)),
    ]);
    el.style.setProperty("--note-ch", String(emptyText.length)); // lets CSS fit the note to the width
    return { id, el, file: null, width, height, cap, reload() {} };
  }

  const iframe = h("iframe", { src: `/design/${file}`, tabIndex: -1, title: file });
  iframe.style.width = `${width}px`;
  iframe.style.height = `${height}px`;
  const el = h("div", { class: "board-frame board-item" }, [cap, h("div", { class: "board-shot" }, [iframe])]);
  const frame = {
    id, el, iframe, file, width, height, cap, fixed,
    reload() {
      try {
        iframe.contentWindow.history.go(0); // reloads the frame only
      } catch (_err) {
        iframe.src = iframe.src;
      }
    },
  };

  if (fixed) return frame;
  iframe.addEventListener("load", () => {
    const d = iframe.contentDocument;
    if (!d) return;
    const height = d.body ? d.body.scrollHeight : d.documentElement.scrollHeight;
    if (height <= 0) return;
    frame.height = Math.max(MIN_H, height);
    iframe.style.height = `${frame.height}px`;
    onMeasured();
  });
  return frame;
}

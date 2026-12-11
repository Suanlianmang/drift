// board/frame.js — one inert design frame (an iframe of /design/<file>) for the
// canvas. The owner supplies `rect` (where it sits) and gets onMeasured() once
// the page's real height is known.

import { h } from "/ui/js/dom.js";
import { MIN_H, START_H } from "/ui/js/board/layout.js";

export function createFrame({ id, file, caption, onMeasured }) {
  const cap = h("div", { class: "board-caption" }, caption);
  if (!file) {
    const el = h("div", { class: "board-frame board-frame-none board-item" }, [
      cap,
      h("div", { class: "board-shot" }, h("div", { class: "frame-none" }, "no variant")),
    ]);
    return { id, el, file: null, height: START_H, cap, reload() {} };
  }

  const iframe = h("iframe", { src: `/design/${file}`, tabIndex: -1, title: file });
  iframe.style.height = `${START_H}px`;
  const el = h("div", { class: "board-frame board-item" }, [cap, h("div", { class: "board-shot" }, [iframe])]);
  const frame = {
    id, el, iframe, file, height: START_H, cap,
    reload() {
      try {
        iframe.contentWindow.history.go(0); // reloads the frame only
      } catch (_err) {
        iframe.src = iframe.src;
      }
    },
  };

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

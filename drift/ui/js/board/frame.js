// board/frame.js — one design frame (an iframe of /design/<file>, inert unless `live`) for the
// canvas. The owner supplies `rect` (where it sits) and gets onMeasured() once
// the page's real height is known.

import { h } from "/ui/js/dom.js";
import { externalIcon } from "/ui/js/icons.js";
import { FRAME_W, MIN_H, START_H } from "/ui/js/board/layout.js";
import { contentBox } from "/ui/js/board/content-box.js";

// What a variant's latest verdict outcome reads as on the board.
export const VERDICT_WORD = { accepted: "Kept", revised: "Revised", rejected: "Dropped" };

// width/height: the frame's width and starting height. Unless `fixed`, the
// frame then grows to the page's content height. fixed: the frame stays exactly
// width x height and taller content scrolls inside it (screen types, d-081).
// empty marks the inert stub of a screen type without a variant (d-076): a
// dashed box that says "missing" and the type size, with no caption (mock B .stub).
// na (with empty) draws the type's N/A stub instead: a tinted box that says "N/A" (mock B .stub.na).
// fit: the frame takes the size of the page's content box (components), measured on every load;
// the iframe keeps the page size, shifted so the box sits at the frame's origin. No box: as unfit.
// live: the page is interactive (hover, press, focus, typing work inside it) instead of a picture; the
// frame carries class "live" and the owner selects it through its caption.
// sizeNote: a string turns the caption into mock B's .cap (name, size, Chosen pill); "" leaves the size out.
// tools: {onOpen} adds an Open-in-new-tab button after the caption, shown on hover and when selected (a caption click opens the sheet).
export function createFrame({
  id, file, caption, onMeasured, width = FRAME_W, height = START_H, empty = false, na = false, fixed = false, fit = false, live = false, sizeNote = null, tools = null,
}) {
  if (!file) {
    const note = empty
      ? h("div", { class: "frame-none" }, h("div", { class: "frame-none-note" }, [h("b", {}, na ? "N/A" : "missing"), h("span", {}, `${width} \u00d7 ${height}`)]))
      : h("div", { class: "frame-none" }, "no variant");
    const cls = `board-frame board-frame-none board-item${empty ? (na ? " board-frame-empty board-frame-na" : " board-frame-empty") : ""}`;
    const el = h("div", { class: cls }, [caption === null ? null : h("div", { class: "board-caption" }, caption), h("div", { class: "board-shot" }, note)]);
    return { id, el, file: null, width, height, cap: null, inert: empty, reload() {} };
  }

  const cap = h("div", { class: "board-caption" }, caption);
  let setCaption = null;
  if (sizeNote !== null) {
    const name = h("span", { class: "cap-name" }, caption);
    const pill = h("span", { class: "cap-pill" }, "Chosen");
    const mark = h("span", { class: "cap-verdict" });
    // data-canvas-ignore: a press on the buttons neither drags the frame nor pans the board.
    const toolBox = tools && h("span", { class: "cap-tools", "data-canvas-ignore": "" }, [
      h("button", { type: "button", class: "cap-tool", "data-tip": "Open in new tab", "data-key": "\u21b5", "data-tip-place": "above", "aria-label": "Open in new tab", onclick: tools.onOpen }, externalIcon()),
    ]);
    cap.replaceChildren(...(sizeNote === "" ? [name] : [name, h("span", { class: "cap-size" }, sizeNote)]), ...(toolBox ? [toolBox] : []));
    // The pill is in the caption only while chosen, so an unchosen caption reads as its name.
    // The verdict mark (Kept / Revise / Dropped) is there only once the board has given one.
    setCaption = (label, chosen, verdict = null) => {
      name.textContent = label;
      if (chosen) (toolBox ? toolBox.before(pill) : cap.appendChild(pill));
      else pill.remove();
      const word = verdict ? VERDICT_WORD[verdict.outcome_type] : null;
      if (word) {
        mark.textContent = word;
        mark.className = `cap-verdict ${verdict.outcome_type}`;
        (toolBox ? toolBox.before(mark) : cap.appendChild(mark));
      } else mark.remove();
    };
  }
  // Not live: inert, so no click, selection, caret or keyboard focus ever reaches the page; it is a picture (open it in a tab to use it).
  const iframe = h("iframe", live ? { src: `/design/${file}`, title: file } : { src: `/design/${file}`, tabIndex: -1, title: file, inert: "" });
  iframe.style.width = `${width}px`;
  iframe.style.height = `${height}px`;
  const shot = h("div", { class: "board-shot" }, [iframe]);
  const el = h("div", { class: `board-frame board-item${live ? " live" : ""}` }, [cap, shot]);
  const frame = {
    id, el, iframe, file, width, height, cap, fixed, setCaption,
    reload() {
      try {
        iframe.contentWindow.history.go(0); // reloads the frame only
      } catch (_err) {
        iframe.src = iframe.src;
      }
    },
  };

  if (fixed) return frame;
  // Measure the loaded page again (its styles changed): the same as on load.
  frame.measure = () => {
    const d = iframe.contentDocument;
    if (!d) return;
    if (fit && fitFrame(frame, shot, d)) {
      onMeasured();
      return;
    }
    if (fit) {
      // No content box (yet): back to the plain page-sized frame.
      shot.classList.remove("fit");
      iframe.style.transform = "";
      iframe.style.width = `${width}px`;
      frame.width = width;
    }
    const height = d.body ? d.body.scrollHeight : d.documentElement.scrollHeight;
    if (height <= 0) return;
    frame.height = Math.max(MIN_H, height);
    iframe.style.height = `${frame.height}px`;
    onMeasured();
  };
  iframe.addEventListener("load", () => frame.measure());
  return frame;
}

// Size the frame to the content box of page `d`; false (frame untouched) if there is none.
function fitFrame(frame, shot, d) {
  const box = contentBox(d);
  if (!box) return false;
  const page = Math.max(d.documentElement.scrollHeight, box.y + box.h);
  frame.width = box.w;
  frame.height = box.h;
  frame.iframe.style.width = `${FRAME_W}px`;
  frame.iframe.style.height = `${page}px`;
  frame.iframe.style.transform = `translate(${-box.x}px, ${-box.y}px)`;
  shot.classList.add("fit");
  return true;
}

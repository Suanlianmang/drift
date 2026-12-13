// board/canvas.js — the generic pannable, zoomable board. It owns the view, the
// tween, selection, the zoom pill, the help card and the Esc ladder, and
// does no I/O. Variant, tile, flow and element boards hand it Items:
//   { id: string, el: HTMLElement.board-item, rect: () => {x0,y0,x1,y1}, iframe? }
// All state lives in this closure; setItems patches it in place and never moves
// the view after the first fit (d-045).
// The inspector is a side sheet on a desktop, a bottom sheet on a phone. Desktop: one open/closed
// state (class has-sheet), toggled by I, the pill's info button, the sheet's close button and Esc;
// selecting a frame never opens it. Its subject is "board" (I and the pill: the entity's details,
// whatever is selected) or "selection" (showSheet, from a caption click or a sheet row: the
// selected variant, which then follows the selection; the entity when nothing is selected). inspector(selId) returns {title, subtitle?, chips, tools, sections};
// the sheet adds the close button. The pill and the canvas talk over two document events,
// "drift:info-toggle" (pill to canvas) and "drift:info-state" {open, subject} (canvas to pill).
// The board slides to make room: when the sheet opens or closes and the view is still the last
// fit (atFit), it fits again into the new free width; if the user moved the view it only pans a
// selected frame out from under the sheet (also when the selection changes while open). The sheet
// Frames are inert pictures unless the owner makes them live (frame.js; then the iframe takes the
// pointer and selection goes through the caption). While a pan or a frame drag runs, the board
// carries class is-dragging and no iframe takes the pointer, so a drag that crosses a live frame
// keeps going. A double-click or double-tap focuses a frame: a view-only zoom to the full board width with the sheet hidden; Esc or Done leaves it, closing the
// sheet and deselecting. Enter on the selected frame calls onOpen(id) (the owner opens it in a new
// tab). Phone: a selection opens the bottom sheet (has-sel) on that frame; I and the pill's info button
// open it on the board's details (has-sheet), as on a desktop. Esc steps back: leave focus, close
// help, close sheet, deselect, then fit. fitRect() (optional) is the world rect Fit shows instead of
// every item; fitTip is the Fit button's hint. Backspace calls onExit (back to the list), if given.

import { h } from "/ui/js/dom.js";
import { closeIcon } from "/ui/js/icons.js";
import { worldDelta } from "/ui/js/board/arrange.js";
import {
  cubicBezier, parseCubicBezier, parseDurationMs, tweenAt,
  fitView, centreView, zoomAt, panBy,
} from "/ui/js/board/zoom.js";

const DRAG_PX = 4;
// Below this zoom the frame captions drop their size, as in mock B (.far .sz).
const FAR_SCALE = 0.4;
const ZOOM_STEP = 1.25;
// A stub narrower than this on screen drops the size line of its note, which would overflow the box.
const STUB_SIZE_MIN_PX = 130;
// fitView needs a viewport larger than twice its 48px padding.
const MIN_VIEWPORT = 100;
// Clear space kept between the lowest fitted item and the top of the zoom pill (mock B avail: zoom top - 20).
const ZOOM_CLEAR = 20;
// The floating pill nav covers the top 68px. Fit adds 48px padding, so 60 puts
// an item's top edge at 108px and its caption (about 30px above it) clear of the pill.
const PILL_CLEAR = 60;
// Phone layout (CSS @media, same query): the nav is a full-width bar, the inspector a bottom sheet,
// the zoom pill only Fit / Done. Mock phone-board: fit pads 8px, 40px of caption room under the bar.
const PHONE_QUERY = "(max-width: 600px)";
const PHONE_PAD = 8;
const PHONE_CAPTION = 40;
const PHONE_DONE_CLEAR = 72;
const SHEET_PEEK_PX = 132;
const SHEET_HALF = 0.55;
const SHEET_STATES = ["peek", "half", "full"];
const SHEET_DRAG_PX = 20;
const SHEET_TAP_PX = 8;
const DOUBLE_TAP_MS = 350;
const DOUBLE_TAP_PX = 24;

export function createCanvas(container, {
  keymap, win = window, help = [], emptyNote = null, inspector = null, onPick = null, onOpen = null,
  dragItems = null, pillExtras = [], extraRects = () => [], fitInset = 0, onExit = null,
  fitRect = null, fitTip = "Fit all",
}) {
  const doc = win.document;
  const css = win.getComputedStyle(doc.documentElement);
  const zoomMs = parseDurationMs(css.getPropertyValue("--board-zoom-ms"));
  const ease = cubicBezier(...parseCubicBezier(css.getPropertyValue("--board-zoom-ease")));

  let view = { x: 0, y: 0, s: 1 };
  let selId = null;
  let focusId = null; // the frame zoomed to full width (view only: frames stay inert)
  let tween = null;
  let raf = 0;
  let drag = null;
  let itemDrag = null; // dragItems candidate: {id, x, y, moved}
  let swallowClick = false;
  let fitted = false;
  let atFit = false; // the view is the last fit: nothing but a fit has moved it since
  let sheetShown = false; // the desktop sheet was showing at the last sheetChanged()
  let viewMoved = false; // the view changed or the board was touched after the first fit (pan, zoom, keys, press)
  let overlayNodes = [];
  const pointers = new Map(); // touch pointers on the board: id -> {x, y}, for pinch
  let pinch = null; // {d, mx, my}: last distance and midpoint of the two touches
  let tap = null; // last touch tap on an item: {id, t, x, y}, for double-tap open
  let sheetOpen = false; // desktop: the side sheet is open
  let sheetSubject = "selection"; // what the open desktop sheet shows: "board" (the whole board) | "selection" (the selected frame, else the board)
  let sheet = "peek"; // phone inspector state: peek | half | full
  let sheetDrag = null; // {y}: a grip/title press on the sheet
  let gestureScale = 1;
  const items = new Map();

  const world = h("div", { class: "board-world" });
  const inspectorEl = inspector ? h("aside", { class: "board-inspector", "data-st": "peek" }) : null;
  const phone = () => win.matchMedia(PHONE_QUERY).matches;
  const pct = h("span", { class: "zoom-pct" }, "100%");
  const zoomBtn = (label, tip, fn, extra = "", key = null) => h("button", { class: `zoom-btn ${extra}`.trim(), "data-tip": tip, "data-key": key, "data-tip-place": "above", "aria-label": tip, onclick: fn }, label);
  const doneBtn = h("button", { class: "zoom-done", "data-tip": "Leave focus", "data-key": "Esc", "data-tip-place": "above", "aria-label": "Leave focus", onclick: () => leaveFocus() }, "Done");
  const zoomPill = h("div", { class: "board-zoom" }, [
    doneBtn,
    zoomBtn("−", "Zoom out", () => stepZoom(1 / ZOOM_STEP), "", "-"),
    pct,
    zoomBtn("+", "Zoom in", () => stepZoom(ZOOM_STEP), "", "="),
    h("span", { class: "zoom-sep" }),
    zoomBtn("Fit", fitTip, () => fit(), "zoom-fit", "F"),
    zoomBtn("100%", "Actual size", () => actualSize(), "", "1"),
    ...(pillExtras.length ? [h("span", { class: "zoom-sep" }), ...pillExtras] : []),
  ]);
  // HELP lists keys, then "sep", then mouse gestures; gestures are plain text, not kbd chips.
  const helpSep = help.indexOf("sep");
  const helpKeys = helpSep < 0 ? help : help.slice(0, helpSep);
  const helpMouse = helpSep < 0 ? [] : help.slice(helpSep + 1);
  const helpGrid = (rows, cell) => h("div", { class: "help-grid" }, rows.flatMap(([label, what]) => [h(cell, {}, label), h("span", {}, what)]));
  const helpCard = h("div", { class: "board-help", hidden: true }, [
    h("div", { class: "help-title" }, "Board keys"),
    helpGrid(helpKeys, "kbd"),
    ...(helpMouse.length ? [h("div", { class: "help-label" }, "Mouse"), helpGrid(helpMouse, "span")] : []),
  ]);
  const helpBtn = h("button", { class: "board-help-btn", "data-tip": "Board keys", "data-key": "?", "data-tip-place": "above", "aria-label": "Board keys", onclick: toggleHelp }, "?");
  function toggleHelp() { helpCard.hidden = !helpCard.hidden; }
  const empty = h("div", { class: "board-empty" }, emptyNote);
  const board = h("div", { class: "board" }, [world, empty, inspectorEl, zoomPill, helpBtn, helpCard]);
  container.appendChild(board);

  // ---- geometry -----------------------------------------------------------
  // Fit covers the items plus whatever the owner draws around them (lane bands).
  function allRect() {
    if (!items.size) return null;
    const rects = [...[...items.values()].map((it) => it.rect()), ...extraRects()];
    return {
      x0: Math.min(...rects.map((r) => r.x0)), y0: Math.min(...rects.map((r) => r.y0)),
      x1: Math.max(...rects.map((r) => r.x1)), y1: Math.max(...rects.map((r) => r.y1)),
    };
  }

  // Board-local viewport: the board minus the inspector card on the right (when shown). Never below
  // MIN_VIEWPORT, so a tiny or not-yet-laid-out window cannot make fitView throw.
  function viewport() {
    const rect = board.getBoundingClientRect();
    if (phone()) return phoneViewport(rect);
    // Reserve the card only while it shows: its left edge, in board coordinates.
    const shown = inspectorEl && !focusId && sheetOpen;
    const reserved = shown ? rect.right - inspectorEl.getBoundingClientRect().left : 0;
    // The zoom pill floats over the board's bottom edge: the viewport ends ZOOM_CLEAR above its top.
    const pillTop = zoomPill.offsetHeight > 0 ? zoomPill.getBoundingClientRect().top - rect.top : rect.height;
    return {
      l: 0,
      t: PILL_CLEAR,
      r: Math.max(rect.width - reserved, MIN_VIEWPORT),
      b: Math.max(Math.min(rect.height, pillTop - ZOOM_CLEAR), MIN_VIEWPORT + PILL_CLEAR),
    };
  }

  // Phone: below the nav bar; above the Done chip while focused, above the bottom sheet while one
  // is open, else above the zoom pill. Mock phone-board avail().
  function phoneViewport(rect) {
    const bar = doc.querySelector(".pill");
    const top = (bar ? bar.getBoundingClientRect().bottom - rect.top : PILL_CLEAR) + PHONE_CAPTION;
    const sheetUp = inspectorEl && (selId !== null || sheetOpen) && !focusId && sheet !== "full";
    let bottom;
    if (focusId) bottom = rect.height - PHONE_DONE_CLEAR;
    else if (sheetUp) bottom = rect.height - sheetHeight(rect) - 8;
    else bottom = zoomPill.offsetHeight > 0 ? zoomPill.getBoundingClientRect().top - rect.top - 12 : rect.height - 12;
    return { l: 8, t: top, r: Math.max(rect.width - 8, MIN_VIEWPORT), b: Math.max(bottom, top + MIN_VIEWPORT) };
  }

  function sheetHeight(rect) {
    return sheet === "peek" ? SHEET_PEEK_PX : Math.round(rect.height * SHEET_HALF);
  }

  // Fit leaves `fitInset` screen px free on the left for the lane labels that hang outside their
  // bands (mock B boxView pl).
  function fitViewport() {
    const vp = viewport();
    if (phone()) return vp; // the lane labels hang off-screen on a phone, as in the mock
    return { ...vp, l: Math.min(vp.l + fitInset, vp.r - MIN_VIEWPORT) };
  }

  function place(id) {
    const it = items.get(id);
    if (!it) return;
    const r = it.rect();
    Object.assign(it.el.style, {
      left: `${r.x0}px`, top: `${r.y0}px`, width: `${r.x1 - r.x0}px`, height: `${r.y1 - r.y0}px`,
    });
  }

  // ---- paint: one transform write per animation frame ---------------------
  function paint() {
    world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.s})`;
    world.style.setProperty("--s", view.s);
    world.classList.toggle("far", view.s < FAR_SCALE);
    board.style.backgroundPosition = `${view.x}px ${view.y}px`;
    pct.textContent = `${Math.round(view.s * 100)}%`;
    for (const it of items.values()) {
      if (it.inert || it.note) it.el.classList.toggle("note-tight", (it.rect().x1 - it.rect().x0) * view.s < STUB_SIZE_MIN_PX);
    }
  }

  function schedule() {
    if (!raf) raf = win.requestAnimationFrame(frame);
  }

  function frame(now) {
    raf = 0;
    if (tween) {
      if (tween.t0 === null) tween.t0 = now;
      const r = tweenAt(tween.from, tween.to, now - tween.t0, zoomMs, ease);
      view = r.view;
      if (r.done) {
        tween = null;
        paint();
        return;
      }
      schedule();
    }
    paint();
  }

  function animateTo(target) {
    viewMoved = true;
    atFit = false;
    tween = { from: view, to: target, t0: null };
    schedule();
  }

  function jumpTo(next) {
    viewMoved = true;
    atFit = false;
    tween = null;
    view = next;
    schedule();
  }

  // ---- inspector and selection ----------------------------------------
  function refreshInspector() {
    if (!inspectorEl) return;
    const grip = h("div", { class: "sheet-grip", "data-canvas-ignore": "" }, h("i"));
    const { title, subtitle = null, chips = [], tools = [], sections } = inspector(sheetSubject === "board" ? null : selId);
    const head = h("div", { class: "sheet-top" }, [
      h("div", { class: "sheet-heading" }, [h("h1", { class: "sheet-title" }, title), subtitle ? h("div", { class: "sheet-sub" }, subtitle) : null]),
      ...chips.filter(Boolean),
      h("span", { class: "sheet-tools" }, [...tools, h("button", { type: "button", class: "sheet-btn", "data-tip": "Close", "data-key": "Esc", "aria-label": "Close", onclick: closeInfo }, closeIcon())]),
    ]);
    inspectorEl.replaceChildren(grip, head, h("div", { class: "sheet-body" }, sections.filter(Boolean)));
    inspectorEl.dataset.st = sheet;
  }

  // Phone sheet: set the state, then bring the selection into the space left above it.
  function setSheet(state) {
    sheet = state;
    inspectorEl.dataset.st = state;
    const it = items.get(selId);
    if (it && state !== "full") animateTo(centreView(it.rect(), viewport(), view.s, view));
  }

  // fitView padding that suits the screen: 48 on desktop, 8 on a phone.
  const fitPad = () => (phone() ? PHONE_PAD : 48);

  function onSheetDown(e) {
    if (!e.target.closest(".sheet-grip, .sh-ti")) return;
    sheetDrag = { y: e.clientY };
    inspectorEl.setPointerCapture(e.pointerId);
  }

  function onSheetUp(e) {
    if (!sheetDrag) return;
    const dy = e.clientY - sheetDrag.y;
    sheetDrag = null;
    const at = SHEET_STATES.indexOf(sheet);
    if (Math.abs(dy) < SHEET_TAP_PX) setSheet(SHEET_STATES[(at + 1) % SHEET_STATES.length]);
    else if (dy < -SHEET_DRAG_PX) setSheet(SHEET_STATES[Math.min(2, at + 1)]);
    else if (dy > SHEET_DRAG_PX) {
      if (at === 0) closeInfo();
      else setSheet(SHEET_STATES[at - 1]);
    }
  }

  const sheetWanted = () => Boolean(inspectorEl) && !phone() && !focusId && sheetOpen;

  // Call after any change of selection or info: slide the board (see the header) when the sheet
  // went hidden <-> shown, or keep a newly selected frame clear of a sheet that stays up.
  function sheetChanged() {
    const shown = sheetWanted();
    const changed = shown !== sheetShown;
    sheetShown = shown;
    if (focusId || !items.size) return;
    if (changed && atFit) fitAnimated();
    else if (shown) revealSelection();
  }

  // Pan, keeping the scale, so the selected frame is not under the sheet; its left edge wins when it is too wide.
  function revealSelection() {
    const it = items.get(selId);
    if (!it) return;
    const r = it.rect();
    const vp = viewport();
    const right = view.x + r.x1 * view.s;
    if (right <= vp.r) return;
    const dx = Math.max(vp.r - right, vp.l + 16 - (view.x + r.x0 * view.s));
    animateTo({ x: view.x + dx, y: view.y, s: view.s });
  }

  function setInfo(open) {
    sheetOpen = open;
    board.classList.toggle("has-sheet", open);
    doc.dispatchEvent(new win.CustomEvent("drift:info-state", { detail: { open, subject: open ? sheetSubject : null } }));
  }

  function closeInfo() {
    setInfo(false);
    if (phone()) select(null); // a phone sheet also stands for the selection: closing it lets go of both
    sheetChanged();
  }

  // Nav Info button and I: the board's own details, even with a frame selected.
  function toggleInfo() {
    const closing = sheetOpen && sheetSubject === "board";
    sheetSubject = "board";
    if (phone() && !closing) sheet = "half";
    setInfo(!closing);
    refreshInspector();
    sheetChanged();
  }

  // A caption click or a sheet row: the selected frame's details.
  function showSheet() {
    sheetSubject = "selection";
    setInfo(true);
    refreshInspector();
    sheetChanged();
  }

  function select(id) {
    if (id !== selId) sheet = "peek";
    // A tap on a phone shows what was tapped: the sheet now stands for the selection, not the board's details.
    if (phone() && id !== null) {
      sheetSubject = "selection";
      if (sheetOpen) setInfo(false);
    }
    selId = id;
    board.classList.toggle("has-sel", id !== null);
    for (const it of items.values()) it.el.classList.toggle("selected", it.id === id);
    refreshInspector();
    sheetChanged();
  }

  function leaveFocus() {
    focusId = null;
    board.classList.remove("is-focus");
    // The sheet stayed hidden while focused; closing it here keeps it from popping up now.
    setInfo(false);
    select(null);
  }

  function focusItem(id) {
    const it = items.get(id);
    if (!it || !it.iframe) return;
    if (focusId && focusId !== id) leaveFocus();
    focusId = id;
    select(id);
    board.classList.add("is-focus");
    animateTo(fitView(it.rect(), viewport(), fitPad()));
  }

  // ---- items -----------------------------------------------------------------
  function drop(id) {
    const it = items.get(id);
    if (focusId === id) leaveFocus();
    if (selId === id) {
      selId = null;
      board.classList.remove("has-sel");
    }
    it.el.remove();
    items.delete(id);
    sheetChanged();
  }

  function setItems(list) {
    const keep = new Set(list.map((it) => it.id));
    for (const id of [...items.keys()]) if (!keep.has(id)) drop(id);
    for (const it of list) {
      const old = items.get(it.id);
      if (old === it) {
        place(it.id);
        continue;
      }
      if (old) {
        if (focusId === it.id) leaveFocus();
        old.el.replaceWith(it.el);
        it.el.classList.toggle("selected", selId === it.id);
      } else {
        world.appendChild(it.el);
      }
      items.set(it.id, it);
      place(it.id);
    }
    empty.hidden = items.size > 0;
    refreshInspector();
    if (!fitted && items.size) {
      fitted = true;
      view = fitView(allRect(), fitViewport(), fitPad());
      atFit = true;
      paint();
    }
  }

  function overlay(nodes) {
    for (const n of overlayNodes) n.remove();
    overlayNodes = nodes;
    for (const n of nodes) world.appendChild(n);
  }

  // ---- input -------------------------------------------------------------------------
  function localPoint(e) {
    const rect = board.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top];
  }

  function onChrome(el) {
    return Boolean(inspectorEl?.contains(el)) || zoomPill.contains(el) || helpBtn.contains(el) || helpCard.contains(el)
      || Boolean(el.closest?.("[data-canvas-ignore]"));
  }

  function itemAt(e) {
    const el = e.target.closest?.(".board-item");
    const it = el && world.contains(el) ? [...items.values()].find((x) => x.el === el) : null;
    return it && !it.inert ? it : null; // an inert item (a type's stub) is background: no select, drag or open
  }

  function onWheel(e) {
    if (onChrome(e.target)) return;
    e.preventDefault();
    const m = e.deltaMode === 1 ? 16 : 1;
    if (e.ctrlKey || e.metaKey) {
      const [px, py] = localPoint(e);
      const factor = Math.min(1.25, Math.max(0.8, Math.exp(-e.deltaY * m * (e.ctrlKey ? 0.01 : 0.002))));
      jumpTo(zoomAt(view, px, py, factor));
    } else {
      jumpTo(panBy(view, -e.deltaX * m, -e.deltaY * m));
    }
  }

  // Frames are drag handles only when the owner passes dragItems; otherwise
  // they are selected and opened, and tiles (onPick) pan.
  function onPointerDown(e) {
    if (e.button !== 0 || onChrome(e.target)) return;
    if (e.pointerType === "touch" && startPinch(e)) return;
    viewMoved = true; // the hand is on the board: a late refit must not move it under the pointer
    tween = null;
    swallowClick = false;
    const hit = itemAt(e);
    if (hit && dragItems && !focusId) {
      itemDrag = { id: hit.id, x: e.clientX, y: e.clientY, moved: false };
      return;
    }
    if (hit && !onPick) return;
    drag = { x: e.clientX, y: e.clientY, moved: false };
  }

  function onItemMove(e) {
    const dx = e.clientX - itemDrag.x;
    const dy = e.clientY - itemDrag.y;
    if (!itemDrag.moved) {
      if (Math.hypot(dx, dy) < DRAG_PX) return;
      board.setPointerCapture(e.pointerId);
      board.classList.add("is-dragging");
      itemDrag.moved = true;
      dragItems.start(itemDrag.id);
    }
    const w = worldDelta(dx, dy, view.s);
    dragItems.move(itemDrag.id, w.dx, w.dy);
  }

  // Two fingers down: drop any one-finger drag (a moved frame is dropped where it is) and track a pinch.
  function startPinch(e) {
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size < 2) return false;
    if (itemDrag) {
      const { id, moved } = itemDrag;
      itemDrag = null;
      if (moved) dragItems.end(id);
    }
    drag = null;
    tween = null;
    const [a, b] = [...pointers.values()];
    pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2 };
    return true;
  }

  function onPinchMove(e) {
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const [a, b] = [...pointers.values()];
    const d = Math.hypot(a.x - b.x, a.y - b.y);
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2;
    const rect = board.getBoundingClientRect();
    const panned = panBy(view, mx - pinch.mx, my - pinch.my);
    jumpTo(pinch.d > 0 ? zoomAt(panned, mx - rect.left, my - rect.top, d / pinch.d) : panned);
    pinch = { d, mx, my };
  }

  function onPointerMove(e) {
    if (pinch && pointers.has(e.pointerId)) {
      onPinchMove(e);
      return;
    }
    if (itemDrag) {
      onItemMove(e);
      return;
    }
    if (!drag) return;
    const dx = e.clientX - drag.x;
    const dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < DRAG_PX) return;
    // Capture only once a real drag starts, so a plain click still targets the tile.
    if (!drag.moved) {
      board.setPointerCapture(e.pointerId);
      board.classList.add("is-dragging");
    }
    drag.moved = true;
    drag.x = e.clientX;
    drag.y = e.clientY;
    jumpTo(panBy(view, dx, dy));
  }

  // Two touches in quick succession on one item focus it, like a double-click (mock phone-board).
  function noteTap(e) {
    const it = itemAt(e);
    const now = e.timeStamp;
    if (it && tap && tap.id === it.id && now - tap.t < DOUBLE_TAP_MS && Math.hypot(e.clientX - tap.x, e.clientY - tap.y) < DOUBLE_TAP_PX) {
      tap = null;
      if (it.id !== focusId) focusItem(it.id);
    } else {
      tap = it ? { id: it.id, t: now, x: e.clientX, y: e.clientY } : null;
    }
  }

  function onPointerUp(e) {
    board.classList.remove("is-dragging");
    if (e.pointerType === "touch") {
      const wasPinch = pinch !== null;
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (wasPinch) {
        drag = null;
        return;
      }
      if (!focusId && !onChrome(e.target) && !(itemDrag?.moved) && !(drag?.moved)) noteTap(e);
    }
    if (itemDrag) {
      const { id, moved } = itemDrag;
      itemDrag = null;
      if (moved) {
        swallowClick = true;
        dragItems.end(id);
      }
      return;
    }
    if (!drag) return;
    const moved = drag.moved;
    drag = null;
    if (!moved && !focusId) select(null);
  }

  function onClick(e) {
    if (swallowClick) {
      swallowClick = false;
      return;
    }
    if (onChrome(e.target)) return;
    const it = itemAt(e);
    if (!it || focusId) return;
    if (onPick) onPick(it.id);
    else select(it.id);
    // A click on a frame's caption also opens its details, on every board.
    if (!onPick && e.target.closest?.(".board-caption")) showSheet();
  }

  function onDblClick(e) {
    const it = itemAt(e);
    if (it && it.id !== focusId && !onChrome(e.target)) focusItem(it.id);
  }

  board.addEventListener("wheel", onWheel, { passive: false });
  board.addEventListener("pointerdown", onPointerDown);
  board.addEventListener("pointermove", onPointerMove);
  board.addEventListener("pointerup", onPointerUp);
  board.addEventListener("pointercancel", onPointerUp);
  board.addEventListener("click", onClick);
  board.addEventListener("dblclick", onDblClick);
  // Safari reports a pinch as gesture events instead of two pointers.
  board.addEventListener("gesturestart", (e) => { e.preventDefault(); tween = null; gestureScale = view.s; });
  board.addEventListener("gesturechange", (e) => {
    e.preventDefault();
    const [px, py] = localPoint(e);
    jumpTo(zoomAt(view, px, py, (gestureScale * e.scale) / view.s));
  });
  board.addEventListener("gestureend", (e) => e.preventDefault());
  if (inspectorEl) {
    inspectorEl.addEventListener("pointerdown", onSheetDown);
    inspectorEl.addEventListener("pointerup", onSheetUp);
  }

  // What Fit shows: the owner's fitRect() (a flow: the lanes' width, not a tall board shrunk to a speck),
  // else every item.
  function fitTarget() {
    return (fitRect && fitRect()) || allRect();
  }

  function fit() {
    const all = fitTarget();
    if (!focusId && all) fitAnimated();
  }

  function fitAnimated() {
    animateTo(fitView(fitTarget(), fitViewport(), fitPad()));
    atFit = true;
  }

  // The first fit ran before the frames knew their sizes. The owner calls this once when they all
  // have; it fits again unless the view was moved since (d-080). `rect` fits that world rect
  // instead of the fit target (a component lane to focus).
  function refit(rect = null) {
    if (viewMoved || !items.size) return;
    view = fitView(rect || fitTarget(), fitViewport(), fitPad());
    atFit = true;
    paint();
  }

  function actualSize() {
    if (focusId || !items.size) return;
    animateTo(centreView(selId ? items.get(selId).rect() : null, viewport(), 1, view));
  }

  function stepZoom(factor) {
    if (focusId) return;
    const vp = viewport();
    animateTo(zoomAt(view, (vp.l + vp.r) / 2, (vp.t + vp.b) / 2, factor));
  }

  if (inspectorEl) doc.addEventListener("drift:info-toggle", toggleInfo);

  const unbind = keymap.bind({
    "1": actualSize,
    f: fit,
    "Shift+1": fit,
    "-": () => stepZoom(1 / ZOOM_STEP),
    "=": () => stepZoom(ZOOM_STEP),
    "Shift++": () => stepZoom(ZOOM_STEP),
    "Shift+?": toggleHelp,
    Escape: () => {
      if (focusId) leaveFocus();
      else if (!helpCard.hidden) helpCard.hidden = true;
      else if (sheetOpen) closeInfo();
      else if (selId) select(null);
      else fit();
    },
    ...(inspectorEl ? { i: toggleInfo } : {}),
    ...(onExit ? { Backspace: onExit } : {}),
    // A focused button keeps its own Enter: it is activated here because the keymap cancels the key.
    ...(onOpen ? { Enter: (e) => (e.target.closest?.("button, a") ? e.target.click() : selId && onOpen(selId)) } : {}),
  }, "board");

  function dispose() {
    unbind();
    doc.removeEventListener("drift:info-toggle", toggleInfo);
    if (raf) win.cancelAnimationFrame(raf);
    raf = 0;
    tween = null;
  }

  empty.hidden = false;
  refreshInspector();
  paint();

  return {
    board, world, setItems, overlay, place, select, showSheet, focus: focusItem, fit, refit, refreshInspector, dispose,
    selectedId: () => selId,
    items: () => items,
    scale: () => view.s,
    fitScale: (rect) => fitView(rect, fitViewport(), fitPad()).s,
  };
}

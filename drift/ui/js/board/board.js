// board/board.js — the variant board: one implicit desktop lane of inert
// frames on a pannable, zoomable canvas, plus an inspector card. All state
// (view, selection, focus, tween) lives in this closure; live-reload patches
// it in place and never reloads the page (d-045).

import { h } from "/ui/js/dom.js";
import {
  cubicBezier, parseCubicBezier, parseDurationMs, tweenAt,
  fitView, centreView, zoomAt, panBy,
} from "/ui/js/board/zoom.js";

const FRAME_W = 1440;
const GAP = 110;
const START_H = 900;
const MIN_H = 200;
const DRAG_PX = 4;
const ZOOM_STEP = 1.25;
// fitView needs a viewport larger than twice its 48px padding.
const MIN_VIEWPORT = 100;
// The floating pill nav covers the top 68px; fitted frames start below it.
const PILL_CLEAR = 24;

const HELP = [
  ["F", "Fit all frames"],
  ["1", "Actual size (selected frame, or centre)"],
  ["Esc", "Leave frame, deselect, then fit"],
  ["Click", "Select a frame"],
  ["Double-click", "Focus a frame and interact"],
  ["Drag", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll", "Zoom at the pointer"],
];

function deltaRow(delta) {
  const description = delta.reason
    || [delta.target, delta.from_val && delta.to_val ? `${delta.from_val} → ${delta.to_val}` : null].filter(Boolean).join(": ")
    || delta.type;

  return h("div", { class: "delta-row" }, [
    h("span", { class: "delta-time" }, delta.created_at),
    h("span", { class: "badge" }, delta.type),
    h("span", {}, description),
  ]);
}

export function createBoard(container, { entityType, entity, deltas, api, keymap, rerender, win = window }) {
  const doc = win.document;
  let variants = entity.variants || [];

  const css = win.getComputedStyle(doc.documentElement);
  const zoomMs = parseDurationMs(css.getPropertyValue("--board-zoom-ms"));
  const ease = cubicBezier(...parseCubicBezier(css.getPropertyValue("--board-zoom-ease")));

  let selectedFile = entity.selected_file;
  let log = deltas;
  let view = { x: 0, y: 0, s: 1 };
  let selId = null;
  let focusId = null;
  let tween = null;
  let raf = 0;
  let drag = null;
  let forwarded = null;
  const frames = new Map();

  const world = h("div", { class: "board-world" });
  const inspector = h("aside", { class: "board-inspector" });
  const pct = h("span", { class: "zoom-pct" }, "100%");
  const zoomBtn = (label, title, fn) => h("button", { class: "zoom-btn", title, "aria-label": title, onclick: fn }, label);
  const zoomPill = h("div", { class: "board-zoom" }, [
    zoomBtn("\u2212", "Zoom out", () => stepZoom(1 / ZOOM_STEP)),
    pct,
    zoomBtn("+", "Zoom in", () => stepZoom(ZOOM_STEP)),
    h("span", { class: "zoom-sep" }),
    zoomBtn("Fit", "Fit all frames (F)", () => fit()),
    zoomBtn("100%", "Actual size (1)", () => actualSize()),
  ]);
  const help = h("div", { class: "board-help", hidden: true }, [
    h("div", { class: "help-title" }, "Board keys"),
    ...HELP.map(([key, what]) => h("div", { class: "help-row" }, [h("kbd", {}, key), h("span", {}, what)])),
  ]);
  const helpBtn = h("button", { class: "board-help-btn", title: "Board keys", "aria-label": "Board keys", onclick: () => { help.hidden = !help.hidden; } }, "?");
  const emptyNote = h("div", { class: "board-empty" }, "No variants yet.");
  const board = h("div", { class: "board" }, [world, emptyNote, inspector, zoomPill, helpBtn, help]);
  container.appendChild(board);

  // ---- geometry -----------------------------------------------------------
  function frameRect(f) {
    const x0 = f.index * (FRAME_W + GAP);
    return { x0, y0: 0, x1: x0 + FRAME_W, y1: f.height };
  }

  function allRect() {
    if (!frames.size) return null;
    const rects = [...frames.values()].map(frameRect);
    return {
      x0: Math.min(...rects.map((r) => r.x0)), y0: 0,
      x1: Math.max(...rects.map((r) => r.x1)), y1: Math.max(...rects.map((r) => r.y1)),
    };
  }

  // Board-local viewport: the board minus the inspector on the right. Never below
  // MIN_VIEWPORT, so a tiny or not-yet-laid-out window cannot make fitView throw.
  function viewport() {
    const rect = board.getBoundingClientRect();
    return {
      l: 0,
      t: PILL_CLEAR,
      r: Math.max(rect.width - inspector.getBoundingClientRect().width, MIN_VIEWPORT),
      b: Math.max(rect.height, MIN_VIEWPORT + PILL_CLEAR),
    };
  }

  // ---- paint: one transform write per animation frame ---------------------
  function paint() {
    world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.s})`;
    world.style.setProperty("--s", view.s);
    board.style.backgroundPosition = `${view.x}px ${view.y}px`;
    pct.textContent = `${Math.round(view.s * 100)}%`;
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
        const after = tween.after;
        tween = null;
        paint();
        if (after) after();
        return;
      }
      schedule();
    }
    paint();
  }

  function animateTo(target, after) {
    tween = { from: view, to: target, t0: null, after };
    schedule();
  }

  function jumpTo(next) {
    tween = null;
    view = next;
    schedule();
  }

  // ---- selection and focus -------------------------------------------------
  function setSelected(id) {
    selId = id;
    for (const f of frames.values()) f.el.classList.toggle("selected", f.variant.id === id);
    renderInspector();
  }

  function forwardEscape(e) {
    if (e.key === "Escape") keymap.handle(e);
  }

  function leaveFocus() {
    const f = frames.get(focusId);
    focusId = null;
    if (!f) return;
    f.el.classList.remove("focused");
    f.iframe.style.pointerEvents = "";
    if (forwarded) forwarded.removeEventListener("keydown", forwardEscape);
    forwarded = null;
    win.focus();
  }

  function attachForward(f) {
    try {
      forwarded = f.iframe.contentDocument;
      forwarded.addEventListener("keydown", forwardEscape);
    } catch (_err) {
      forwarded = null;
    }
  }

  function focusFrame(id) {
    const f = frames.get(id);
    if (!f) return;
    if (focusId && focusId !== id) leaveFocus();
    focusId = id;
    setSelected(id);
    f.el.classList.add("focused");
    f.iframe.style.pointerEvents = "auto";
    attachForward(f);
    animateTo(fitView(frameRect(f), viewport()), () => {
      if (focusId === id) f.iframe.contentWindow.focus();
    });
  }

  function frameAt(e) {
    const hit = doc.elementFromPoint(e.clientX, e.clientY);
    const el = hit && hit.closest(".board-frame");
    return el && board.contains(el) ? [...frames.values()].find((f) => f.el === el) : null;
  }

  // ---- frames ----------------------------------------------------------------
  function frameLabel(v) {
    return v.label || v.file;
  }

  function addFrame(variant, index) {
    const iframe = h("iframe", { src: `/design/${variant.file}`, tabIndex: -1, title: frameLabel(variant) });
    const cap = h("div", { class: "board-caption" }, frameLabel(variant));
    const el = h("div", { class: "board-frame" }, [cap, h("div", { class: "board-shot" }, [iframe])]);
    const f = { variant, index, el, iframe, cap, height: START_H };
    iframe.style.height = `${START_H}px`;
    iframe.addEventListener("load", () => {
      measure(f);
      if (focusId === f.variant.id) attachForward(f);
    });
    frames.set(variant.id, f);
    world.appendChild(el);
    place(f);
  }

  function place(f) {
    f.el.style.left = `${f.index * (FRAME_W + GAP)}px`;
    f.el.style.height = `${f.height}px`;
    f.iframe.style.height = `${f.height}px`;
  }

  function measure(f) {
    const d = f.iframe.contentDocument;
    if (!d) return;
    const height = d.body ? d.body.scrollHeight : d.documentElement.scrollHeight;
    if (height <= 0) return;
    f.height = Math.max(MIN_H, height);
    place(f);
  }

  variants.forEach(addFrame);

  // ---- inspector ----------------------------------------------------------------
  async function selectVariant(variant) {
    try {
      await api.selectVariant(entityType, variant.id);
      // Success broadcasts an SSE "reload" (any non-elements /api mutation);
      // data() below patches the board in place.
    } catch (err) {
      alert(`Failed to select variant: ${err.message}`);
      await rerender();
    }
  }

  function entitySection() {
    const rows = [["Hypothesis", entity.hypothesis], ["Focus", entity.focus], ["Rationale", entity.rationale]].filter(([, v]) => v);
    return h("div", { class: "inspector-section" }, [
      h("div", { class: "inspector-name" }, [
        h("span", { class: "inspector-title" }, entity.name),
        h("span", { class: `badge status-${entity.status}` }, entity.status),
      ]),
      rows.length ? h("dl", { class: "inspector-facts" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])) : null,
    ]);
  }

  function renderInspector() {
    const f = frames.get(selId);
    const parts = [];
    if (!f) parts.push(entitySection());
    if (f) {
      const v = f.variant;
      const isSelected = v.file === selectedFile;
      parts.push(h("div", { class: "inspector-section" }, [
        h("div", { class: "inspector-title" }, frameLabel(v)),
        h("div", { class: "card-meta" }, [
          isSelected ? h("span", { class: "badge status-approved" }, "selected") : h("span", { class: "badge" }, v.file),
        ]),
        v.rationale ? h("div", { class: "card-meta" }, v.rationale) : null,
        h("div", { class: "card-actions" }, [
          isSelected ? null : h("button", { class: "btn", onclick: () => selectVariant(v) }, "Select this variant"),
          h("button", { class: "btn", onclick: () => win.open(`/design/${v.file}`, "_blank", "noopener") }, "Open"),
        ]),
      ]));
    }
    parts.push(h("div", { class: "inspector-section" }, [
      h("div", { class: "section-title" }, `Decision log (${log.length})`),
      log.length
        ? h("div", { class: "delta-list" }, log.map(deltaRow))
        : h("div", { class: "card-meta" }, "No decisions logged yet."),
    ]));
    inspector.replaceChildren(...parts);
  }

  // ---- input -------------------------------------------------------------------------
  function localPoint(e) {
    const rect = board.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top];
  }

  function onChrome(el) {
    return inspector.contains(el) || zoomPill.contains(el) || helpBtn.contains(el) || help.contains(el);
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

  function onPointerDown(e) {
    if (e.button !== 0 || onChrome(e.target)) return;
    tween = null;
    if (frameAt(e)) return;
    drag = { x: e.clientX, y: e.clientY, moved: false };
    board.setPointerCapture(e.pointerId);
  }

  function onPointerMove(e) {
    if (!drag) return;
    const dx = e.clientX - drag.x;
    const dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < DRAG_PX) return;
    drag.moved = true;
    drag.x = e.clientX;
    drag.y = e.clientY;
    jumpTo(panBy(view, dx, dy));
  }

  function onPointerUp() {
    if (!drag) return;
    const moved = drag.moved;
    drag = null;
    if (!moved && !focusId) setSelected(null);
  }

  function onClick(e) {
    const f = frameAt(e);
    if (f && !focusId) setSelected(f.variant.id);
  }

  function onDblClick(e) {
    const f = frameAt(e);
    if (f && f.variant.id !== focusId) focusFrame(f.variant.id);
  }

  board.addEventListener("wheel", onWheel, { passive: false });
  board.addEventListener("pointerdown", onPointerDown);
  board.addEventListener("pointermove", onPointerMove);
  board.addEventListener("pointerup", onPointerUp);
  board.addEventListener("pointercancel", onPointerUp);
  board.addEventListener("click", onClick);
  board.addEventListener("dblclick", onDblClick);

  function fit() {
    const all = allRect();
    if (!focusId && all) animateTo(fitView(all, viewport()));
  }

  function actualSize() {
    if (focusId || !frames.size) return;
    animateTo(centreView(selId ? frameRect(frames.get(selId)) : null, viewport(), 1, view));
  }

  function stepZoom(factor) {
    if (focusId) return;
    const vp = viewport();
    animateTo(zoomAt(view, (vp.l + vp.r) / 2, (vp.t + vp.b) / 2, factor));
  }

  const unbind = keymap.bind({
    "1": actualSize,
    f: fit,
    "Shift+1": fit,
    Escape: () => {
      if (focusId) leaveFocus();
      else if (!help.hidden) help.hidden = true;
      else if (selId) setSelected(null);
      else fit();
    },
  }, "board");

  // ---- live handlers (d-045) ----------------------------------------------------------------
  function design(files) {
    for (const f of frames.values()) {
      if (!files.includes(f.variant.file)) continue;
      try {
        f.iframe.contentWindow.history.go(0); // reloads the frame only
      } catch (_err) {
        f.iframe.src = f.iframe.src;
      }
    }
  }

  async function data() {
    const [next, nextLog] = await Promise.all([api.getEntity(entityType, entity.id), api.entityDeltas(entityType, entity.id)]);
    if (!next) return;
    variants = next.variants || [];
    selectedFile = next.selected_file;
    log = nextLog;
    const ids = new Set(variants.map((v) => v.id));
    for (const [id, f] of frames) {
      if (ids.has(id)) continue;
      if (focusId === id) leaveFocus();
      if (selId === id) selId = null;
      f.el.remove();
      frames.delete(id);
    }
    variants.forEach((v, index) => {
      const f = frames.get(v.id);
      if (!f) return addFrame(v, index);
      f.variant = v;
      f.index = index;
      f.cap.textContent = frameLabel(v);
      place(f);
    });
    emptyNote.hidden = frames.size > 0;
    renderInspector();
  }

  function dispose() {
    unbind();
    if (raf) win.cancelAnimationFrame(raf);
    raf = 0;
    tween = null;
    if (forwarded) forwarded.removeEventListener("keydown", forwardEscape);
    forwarded = null;
  }

  emptyNote.hidden = frames.size > 0;
  renderInspector();
  if (frames.size) view = fitView(allRect(), viewport());
  paint();

  return { design, data, elements() {}, dispose };
}

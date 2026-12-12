// board/lane.js — one lane of the variant board: the frames of one screen type
// (or, for components, all variants in one unlabelled pseudo-lane). It owns its
// frames' lane-relative layout, drag/push/glide and tidy; the board stacks the
// lanes (lanes.js) and saves. Lanes never see each other's frames, so a push in
// one lane cannot move or overlap a frame of another (d-078).

import { h } from "/ui/js/dom.js";
import { createFrame } from "/ui/js/board/frame.js";
import { dragRekey, dragStart, dragTo, laneBounds, orderByX, placeAfter, resolve, tidy } from "/ui/js/board/arrange.js";
import { laneLabel } from "/ui/js/board/lanes.js";

function need(ok, msg) {
  if (!ok) throw new Error(msg);
}

export function createLane({ key, name = null, width, height, win, onChange, onDrop, label = null, stub: makeStub = null }) {
  need(Number.isInteger(width) && width > 0, `lane width must be a positive integer: ${width}`);
  need(Number.isInteger(height) && height > 0, `lane height must be a positive integer: ${height}`);
  need(typeof onChange === "function" && typeof onDrop === "function", "lane needs onChange and onDrop");

  let order = []; // variant frames in variant order; each carries variantId
  let rects = []; // lane-relative, parallel to order
  const pos = new Map(); // frame id -> {x, y}, lane-relative world px
  // Frames whose position layout() picked (after the rightmost frame), not saved, dragged or
  // tidied: placed afresh on every layout, so a frame that changes width (fit) reflows the rest.
  const auto = new Set();
  let box = null; // laneBounds of rects (grown while dragging, d-041), see bounds()
  let top = 0; // world y of lane-relative y = 0
  let stub = null; // the inert empty frame of a type without variants (d-076)
  let stubName = null; // the type name its note was built for
  let stubNa = false; // whether it was built as the N/A stub
  // While a frame is dragged (and after release, until pushed frames are home):
  // { id, ids, state, dx, dy, released, raf }, as the board had it before lanes.
  let drag = null;

  const nameEl = h("b", { class: "board-lane-name" });
  const sizeEl = h("span", { class: "board-lane-size" });
  const countEl = h("span", { class: "board-lane-count" });
  // Spaces between the parts keep textContent readable; the grid ignores them.
  // The components board passes its own `label` node (and `stub`, the item of a lane without frames) and never drags.
  const labelEl = label || (name === null ? null : h("div", { class: "board-lane-label" }, [nameEl, " ", sizeEl, " ", countEl]));
  const el = h("div", { class: "board-lane" }, labelEl ? [labelEl] : []);
  const stubRect = { x0: 0, y0: 0, x1: width, y1: height };
  // A screen-type lane never shrinks past one type frame at its origin (mock B
  // extent): its box always holds [0, width] x [0, height]. The components
  // pseudo-lane hugs its frames as before.
  function bounds(prev, grow) {
    const floor = name === null ? [] : [stubRect];
    return laneBounds([...rects, ...floor], prev, { dragging: grow });
  }
  const world = (r) => ({ x0: r.x0, y0: r.y0 + top, x1: r.x1, y1: r.y1 + top });

  // The band in world px: the box at this lane's top (mock B extent: each band starts at its own left).
  function band() {
    if (!box) return null;
    return { x0: box.x0, y0: box.y0 + top, x1: box.x1, y1: box.y1 + top };
  }

  function drawBand() {
    const b = band();
    el.hidden = !b;
    if (!b) return;
    Object.assign(el.style, { left: `${b.x0}px`, top: `${b.y0}px`, width: `${b.x1 - b.x0}px`, height: `${b.y1 - b.y0}px` });
  }

  function drawLabel(laneName, count, na) {
    if (!labelEl || label) return; // an owner's label is kept current by the owner
    const [n, size, c] = laneLabel({ name: laneName, width, height, count, na });
    nameEl.textContent = n;
    sizeEl.textContent = size;
    countEl.textContent = c;
  }

  // Adopt rects as the layout (unsaved); `grow` keeps the lane from shrinking mid-drag.
  function apply(next, grow = false) {
    rects = next;
    auto.clear();
    order.forEach((f, i) => {
      pos.set(f.id, { x: next[i].x0, y: next[i].y0 });
      f.rect = () => world(rects[i]);
    });
    box = bounds(box, grow);
    drawBand();
    onChange(lane);
  }

  // Saved or kept positions where known, else after the rightmost frame; then
  // frames that grew are pushed apart. Never saved here.
  function layout() {
    const acc = [];
    const placed = [];
    for (const f of order) {
      const p = drag || !auto.has(f.id) ? pos.get(f.id) : null;
      const w = f.width ?? width; // fit frames (components) take their content's width
      if (!p) placed.push(f.id);
      acc.push(p ? { x0: p.x, y0: p.y, x1: p.x + w, y1: p.y + f.height } : placeAfter(acc, f.height, { w }));
    }
    const next = resolve(acc);
    const ended = drag ? !rekeyDrag(next) : false;
    apply(next, Boolean(drag));
    for (const id of placed) auto.add(id);
    if (ended) onDrop(lane);
  }

  // Frames were added, removed or resized mid-drag: carry the drag state over
  // by frame id. The dragged frame removed ends the drag where it stands
  // (returns false; the caller saves once the new layout is applied).
  function rekeyDrag(next) {
    const ids = order.map((f) => f.id);
    const i = ids.indexOf(drag.id);
    if (i < 0) {
      stopDrag();
      return false;
    }
    drag.state = dragRekey(drag.state, next, ids.map((id) => drag.ids.indexOf(id)), i);
    drag.ids = ids;
    return true;
  }

  // Drop any drag state (and its pending glide step) without saving.
  function stopDrag() {
    if (drag) win.cancelAnimationFrame(drag.raf);
    drag = null;
  }

  // The drag is over: forget it, shrink the band to fit and hand the drop over once.
  function endDrag() {
    stopDrag();
    box = bounds(null, false);
    drawBand();
    onChange(lane);
    onDrop(lane);
  }

  // The pointer is up but frames still glide home, and the board must move on:
  // bring them home at once and drop.
  function finishGlide() {
    for (let k = 0; k < 10000 && !drag.state.settled; k++) drag.state = dragTo(drag.state, drag.dx, drag.dy);
    apply(drag.state.rects, true);
    endDrag();
  }

  function dragStep() {
    drag.state = dragTo(drag.state, drag.dx, drag.dy);
    apply(drag.state.rects, true);
  }

  // A frame the drag let go slides home a bit per call (arrange.js bounds it):
  // keep stepping once per animation frame until all are home or blocked; then,
  // if the pointer is up, drop.
  function settleDrag() {
    if (!drag.state.settled) {
      if (!drag.raf) {
        drag.raf = win.requestAnimationFrame(() => {
          if (!drag) return;
          drag.raf = 0;
          dragStep();
          settleDrag();
        });
      }
      return;
    }
    if (drag.released) endDrag();
  }

  function stubFrame(laneName, na) {
    const f = makeStub ? makeStub() : createFrame({ id: `empty:${key}`, file: null, caption: null, width, height, empty: true, na, onMeasured() {} });
    f.rect = () => world(stubRect);
    stubName = laneName;
    stubNa = na;
    return f;
  }

  function sync({ name: laneName, frames, saved, na = false }) {
    need(Array.isArray(frames), "frames must be an array");
    need(frames.every((f) => Number.isInteger(f.variantId)), "every lane frame needs a variantId");
    drawLabel(laneName, frames.length, na);
    order = frames;
    const ids = new Set(frames.map((f) => f.id));
    for (const id of [...pos.keys()]) if (!ids.has(id)) pos.delete(id);
    for (const f of frames) {
      if (drag && pos.has(f.id)) continue; // an SSE refresh mid-drag must not snap back
      const p = saved.get(f.id);
      auto.delete(f.id);
      if (p) pos.set(f.id, { x: p.x, y: p.y });
      else pos.delete(f.id);
    }
    if (frames.length) {
      stub = null;
      layout();
      return;
    }
    // No variant frames: the dragged one (if any) is gone with nothing left to save here.
    stopDrag();
    rects = [];
    if (laneName !== null) {
      if (!stub || stubName !== laneName || stubNa !== na) stub = stubFrame(laneName, na);
      box = bounds(null, false);
    } else {
      stub = null;
      box = null;
    }
    drawBand();
    onChange(lane);
  }

  const lane = {
    key, width, height, el,
    sync,
    items: () => (order.length ? order : stub ? [stub] : []),
    has: (id) => order.some((f) => f.id === id),
    box: () => box,
    band,
    get top() { return top; },
    // Where the board stacked this lane: its world top.
    place(nextTop) {
      need(Number.isFinite(nextTop), `lane top must be finite: ${nextTop}`);
      top = nextTop;
      drawBand();
    },
    relayout() {
      if (order.length) layout();
    },
    dragStart(id) {
      const i = order.findIndex((f) => f.id === id);
      need(i >= 0, `not a frame of this lane: ${id}`);
      if (drag?.released) finishGlide(); // grabbed again while frames still glide home
      stopDrag();
      drag = { id, ids: order.map((f) => f.id), state: dragStart(rects, i), dx: 0, dy: 0, released: false, raf: 0 };
    },
    dragMove(dx, dy) {
      if (!drag || drag.released) return; // the dragged frame was removed mid-drag
      drag.dx = dx;
      drag.dy = dy;
      dragStep();
      settleDrag();
    },
    dragEnd() {
      if (!drag) return;
      drag.released = true;
      settleDrag();
    },
    finish() {
      if (drag?.released) {
        finishGlide();
        return;
      }
      if (!drag) return;
      stopDrag();
      box = bounds(null, false);
      drawBand();
      onChange(lane);
    },
    stop: stopDrag,
    get dragging() { return drag !== null; },
    // Mock B isRow: every frame already sits in the tidy row (its order kept) at y = 0.
    isRow() {
      const row = tidy(rects, orderByX(rects));
      return rects.every((r, i) => Math.abs(r.x0 - row[i].x0) < 0.5 && Math.abs(r.y0) < 0.5);
    },
    tidyRow(byX) {
      if (!order.length) return;
      stopDrag();
      box = null;
      apply(tidy(rects, byX ? orderByX(rects) : order.map((_, i) => i)));
    },
    rows: () => order.map((f, i) => ({ variant_id: f.variantId, x: rects[i].x0, y: rects[i].y0 })),
  };
  return lane;
}

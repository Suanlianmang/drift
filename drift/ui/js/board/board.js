// board/board.js — the variant board: one lane of inert frames per screen type
// (components: one unlabelled lane) on the generic canvas, plus its side sheet: the
// entity info (About, Variants, Structure, Decision log) or the selected variant. Lanes stack top to bottom around the dragged lane (lanes.js); one save
// carries every lane's rows. Live reload patches frames in place (d-045).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { createFrame } from "/ui/js/board/frame.js";
import { aboutSection, conditionsSection, deltaLog, entityHead, noteHandlers, notesSection, sheetSection, structureSection } from "/ui/js/board/inspector-parts.js";
import { createLane } from "/ui/js/board/lane.js";
import { LANE_GAP, laneChoice, stackLanes, variantCaption } from "/ui/js/board/lanes.js";
import { LANE_PAD } from "/ui/js/board/arrange.js";
import { FRAME_W, START_H } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";
import { openUrl } from "/ui/js/board/view-url.js";
import { chooseVariant, saveVerdict, variantSheet, variantsSection } from "/ui/js/board/variant-sheet.js";
import { createVariantStyles, keepingParamFocus } from "/ui/js/board/variant-styles.js";
import { differences, differencesSection, loadedPage } from "/ui/js/board/variant-review.js";

const HELP = [
  ["/", "Find"],
  ["S", "Switch board"],
  ["[ ]", "Previous / next board"],
  ["\u232b", "Back to the list"],
  ["F", "Fit all frames"],
  ["1", "Actual size (selected frame, or centre)"],
  ["- =", "Zoom out / in"],
  ["I", "Show / hide board details"],
  ["\u21b5", "Open selected in new tab"],
  ["T", "Tidy: one row per lane"],
  ["\u21e7T", "Creation order"],
  ["Esc", "Leave focus, close help, close sheet, deselect, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Select a frame"],
  ["Dbl-click, double-tap", "Focus a frame"],
  ["Drag frame", "Move it; others are pushed"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll, pinch", "Zoom at the pointer"],
];


// The lanes the entity asks for: one per screen type (screens), else one
// unlabelled pseudo-lane holding every variant (components, older payloads).
function laneSpecs(ent) {
  const list = ent.variants || [];
  if (!ent.lanes) return [{ key: null, name: null, width: FRAME_W, height: START_H, ids: list.map((v) => v.id) }];
  return ent.lanes.map((l) => ({ key: l.type_id, name: l.name, width: l.width, height: l.height, ids: l.variant_ids, na: Boolean(l.na) }));
}

export function createBoard(container, { entityType, entity, deltas, api, keymap, rerender, navigate, win = window }) {
  let current = entity;
  let log = deltas;
  let notes = [];
  const noteWrites = noteHandlers(api, entityType, entity.id, win);
  let lanes = [];
  const frames = new Map(); // item id -> variant frame
  const variants = new Map(); // item id -> variant
  const ordinals = new Map(); // variant id -> 1-based place among the entity's variants, creation order
  const frameLabel = (v) => variantCaption({ ordinal: ordinals.get(v.id), label: v.label, file: v.file });
  // The lane that stays put on screen while the others stack around it: the
  // last dragged lane (d-078), by key; starts as lane 0 at world y 0.
  let anchorKey;
  let anchorTop = 0;
  let dragLane = null; // the lane the current pointer drag started in
  // Ids of the first sync's frames that have not reported their height yet; when
  // the last one does, the canvas fits once more (d-080). null once done.
  let unmeasured = null;
  // The Styles section of a variant's sheet (screens: its frames; typing repaints all of them).
  const styles = createVariantStyles({ api, frames: () => [...frames.values()], onError: (msg) => win.alert(msg) });
  // Rebuild the sheet, keeping a Styles input that is being typed in.
  const refreshSheet = () => keepingParamFocus(container, () => canvas.refreshInspector());

  function measured(id) {
    laneOf(id)?.relayout();
    if (unmeasured && unmeasured.delete(id)) refitWhenMeasured();
  }

  function refitWhenMeasured() {
    if (unmeasured.size > 0) return;
    unmeasured = null;
    canvas.refit();
  }

  function restack() {
    if (!lanes.length) return;
    let anchor = lanes.findIndex((l) => l.key === anchorKey);
    if (anchor < 0) {
      anchor = 0;
      anchorKey = lanes[0].key;
      anchorTop = lanes[0].top;
    }
    const boxes = lanes.map((l) => l.box());
    // Mock B keeps LGAP between one lane's frames and the next's; a box also holds
    // the band pad on both sides, so the box gap is LGAP less both pads.
    const tops = stackLanes(boxes, { anchor, anchorTop, gap: LANE_GAP - 2 * LANE_PAD });
    lanes.forEach((l, k) => l.place(tops[k]));
    for (const l of lanes) for (const it of l.items()) canvas.place(it.id);
    syncTidy();
  }

  function laneOf(id) {
    return lanes.find((l) => l.has(id)) || null;
  }

  async function savePositions() {
    const rows = lanes.flatMap((l) => l.rows());
    try {
      await api.savePositions(entityType, entity.id, rows);
    } catch (err) {
      win.alert(`Failed to save positions: ${err.message}`);
      await rerender();
    }
  }

  const dragItems = {
    start(id) {
      const lane = laneOf(id);
      if (!lane) return; // the empty frame of a type is inert (d-076)
      for (const l of lanes) if (l !== lane && l.dragging) l.finish();
      dragLane = lane;
      anchorKey = lane.key;
      anchorTop = lane.top;
      lane.dragStart(id);
    },
    move(id, dx, dy) {
      if (dragLane) dragLane.dragMove(dx, dy);
    },
    end() {
      if (dragLane) dragLane.dragEnd();
      dragLane = null;
    },
  };

  function hasFrames() {
    return lanes.some((l) => l.rows().length > 0);
  }

  // Mock B syncTidy: the Tidy button is there only while some lane is not yet a row.
  function syncTidy() {
    tidyBtn.hidden = lanes.every((l) => l.isRow());
  }

  // Mock B tidy: one row per lane, then the whole board glides into view.
  function glide() {
    canvas.world.classList.add("glide");
    win.setTimeout(() => canvas.world.classList.remove("glide"), 340);
    canvas.fit();
  }

  async function tidyNow() {
    if (!hasFrames()) return;
    for (const l of lanes) l.tidyRow(true);
    glide();
    await savePositions();
  }

  async function creationOrder() {
    if (!hasFrames()) return;
    for (const l of lanes) l.stop();
    try {
      await api.clearPositions(entityType, entity.id);
    } catch (err) {
      win.alert(`Failed to clear positions: ${err.message}`);
      await rerender();
      return;
    }
    for (const l of lanes) l.tidyRow(false);
    glide();
  }

  const openVariant = (v) => win.open(openUrl(v.file, laneOfVariant(v)), "_blank", "noopener");

  const selectVariant = (variant) => chooseVariant(api, variant, { win, rerender });

  function onMore(anchor) {
    openMenu({ anchor, keymap, win, items: entityActions(entityType, current, { api, win, navigate, onBoard: true }) });
  }

  const laneOfVariant = (v) => (current.lanes || []).find((l) => l.variant_ids.includes(v.id));

  // The chosen variant of the same screen type, when it is another variant than `v`; else null.
  function chosenOfType(v) {
    const lane = laneOfVariant(v);
    if (!lane) return null;
    const chosen = (current.variants || []).find((c) => c.file === current.selected_file && lane.variant_ids.includes(c.id));
    return chosen && chosen !== v ? chosen : null;
  }

  // Differences against the chosen variant of v's own type: none if v is it, or the type has none.
  function differencesFor(v) {
    const chosen = chosenOfType(v);
    if (!chosen) return null;
    const page = (x) => loadedPage(frames.get(`variant:${x.id}`));
    return differencesSection(frameLabel(chosen), differences(page(chosen), page(v)));
  }

  // The selected variant's sheet.
  function sheetForVariant(v) {
    const lane = laneOfVariant(v);
    return variantSheet({
      variant: v, caption: frameLabel(v), chosen: v.file === current.selected_file,
      where: lane ? `${lane.name} ${lane.width}\u00d7${lane.height}` : null,
      onSelect: () => selectVariant(v), onOpen: () => openVariant(v),
      locked: current.status === "finalised",
      onVerdict: (outcome, note) => saveVerdict(api, v, outcome, note, { win, rerender }),
      sections: [styles.section(frames.get(`variant:${v.id}`)), differencesFor(v), perTypeSection(),
        notesSection(notes.filter((n) => n.variant_id === v.id), log.filter((d) => d.variant_id === v.id), { variantId: v.id, ...noteWrites }),
        deltaLog(log)],
    });
  }

  // One row per variant: caption, Chosen badge, lane name. A click selects its frame.
  function sheetVariants() {
    const list = current.variants || [];
    // The canvas paints once before the first sync has numbered the variants; setItems repaints after it.
    if (!list.length || !ordinals.size) return null;
    return variantsSection({
      variants: list, caption: frameLabel, selectedFile: current.selected_file, meta: (v) => laneOfVariant(v)?.name,
      onPick: (v) => { canvas.select(`variant:${v.id}`); canvas.showSheet(); },
    });
  }

  // Mock B "Selected per type": per lane, N/A, the selected variant when it is of that type, or why not.
  function perTypeSection() {
    if (!current.lanes) return null;
    const rows = current.lanes.flatMap((l) => {
      const chosen = (current.variants || []).find((v) => v.file === current.selected_file && l.variant_ids.includes(v.id));
      const text = laneChoice({ na: Boolean(l.na), count: l.variant_ids.length, chosenCaption: chosen ? frameLabel(chosen) : null });
      return [h("dt", {}, l.name), h("dd", { class: chosen ? "per-type-chosen" : "" }, text)];
    });
    return sheetSection("Selected per type", h("dl", { class: "inspector-facts per-type" }, rows));
  }

  function inspector(selId) {
    const v = variants.get(selId);
    if (v) return sheetForVariant(v);
    return { ...entityHead(current, { onMore }), sections: [aboutSection(current), conditionsSection(current), sheetVariants(), structureSection(current), notesSection(notes, log, noteWrites), deltaLog(log)] };
  }

  const tidyBtn = h("button", { class: "zoom-btn", "data-tip": "Tidy", "data-key": "T", "data-tip-place": "above", "aria-label": "Tidy", onclick: tidyNow }, "Tidy");
  const canvas = createCanvas(container, {
    keymap, win, help: HELP, emptyNote: "No variants yet.", inspector, dragItems, onOpen: (id) => openVariant(variants.get(id)), pillExtras: [tidyBtn],
    onExit: () => navigate(`${entityType}s`),
    // Room for the lane labels that hang left of the bands (mock B fits with 170px of left pad).
    fitInset: entity.lanes ? 130 : 0,
    // Fit also covers screen-type lane bands (they reach past the frames to the
    // lane origin); the components board fits its frames as before.
    extraRects: () => (lanes[0]?.key === null ? [] : lanes.map((l) => l.band()).filter((b) => b !== null)),
  });
  const unbindKeys = keymap.bind({ t: tidyNow, "Shift+t": creationOrder }, "board");

  const isChosen = (v) => v.file === current.selected_file;

  // A frame is kept across syncs only while its size rule is unchanged (d-077, d-081).
  function frameFor(v, { key, width, height }) {
    const fixed = key !== null;
    const fit = key === null; // components: the frame takes its content's size
    const id = `variant:${v.id}`;
    variants.set(id, v);
    const old = frames.get(id);
    if (old && (fit || old.width === width) && old.fixed === fixed && (!fixed || old.height === height)) {
      old.setCaption(frameLabel(v), isChosen(v), v.verdict);
      return old;
    }
    // Screen-type lanes show frames at exactly the type size (d-081); the
    // components pseudo-lane (key null) keeps growing to content height.
    const f = createFrame({ id, file: v.file, caption: frameLabel(v), width, height, fixed, fit, sizeNote: fixed ? `${width} \u00d7 ${height}` : "", tools: { onOpen: () => openVariant(v) }, onMeasured: () => measured(id) });
    f.setCaption(frameLabel(v), isChosen(v), v.verdict);
    f.variantId = v.id;
    // After the page loaded: paint the style drafts into it, and rebuild the sheet that lists its
    // elements or compares against it.
    f.iframe.addEventListener("load", () => {
      styles.loadedFrame(f);
      if (variants.has(canvas.selectedId())) refreshSheet();
    });
    frames.set(id, f);
    return f;
  }

  function laneFor(spec) {
    const old = lanes.find((l) => l.key === spec.key);
    if (old && old.width === spec.width && old.height === spec.height) return old;
    return createLane({
      key: spec.key, name: spec.name, width: spec.width, height: spec.height, win,
      onChange: restack, onDrop: savePositions,
    });
  }

  function sync(ent) {
    const specs = laneSpecs(ent);
    ordinals.clear();
    (ent.variants || []).forEach((v, i) => ordinals.set(v.id, i + 1));
    const byId = new Map((ent.variants || []).map((v) => [v.id, v]));
    const next = specs.map(laneFor);
    for (const l of lanes) {
      if (next.includes(l)) continue;
      l.stop(); // a lane that went away (or was resized) drops its drag unsaved
      if (dragLane === l) dragLane = null;
    }
    const laneSetChanged = next.length !== lanes.length || next.some((l, k) => l !== lanes[k]);
    lanes = next;
    const keep = new Set();
    specs.forEach((spec, k) => {
      const list = spec.ids.map((id) => byId.get(id)).filter(Boolean);
      const laneFrames = list.map((v) => frameFor(v, spec));
      for (const f of laneFrames) keep.add(f.id);
      const saved = new Map(list.map((v) => [`variant:${v.id}`, v.pos || null]));
      lanes[k].sync({ name: spec.name, frames: laneFrames, saved, na: spec.na === true });
    });
    for (const id of [...frames.keys()]) {
      if (keep.has(id)) continue;
      frames.delete(id);
      variants.delete(id);
      if (unmeasured && unmeasured.delete(id)) refitWhenMeasured();
    }
    if (laneSetChanged) canvas.overlay(lanes.map((l) => l.el));
    restack();
    canvas.setItems(lanes.flatMap((l) => l.items()));
  }

  sync(current);
  // Only frames that grow to content height report a height worth refitting for.
  const growing = [...frames.values()].filter((f) => !f.fixed).map((f) => f.id);
  if (growing.length) unmeasured = new Set(growing);

  async function data() {
    const [next, nextLog, nextNotes] = await Promise.all([
      api.getEntity(entityType, entity.id), api.entityDeltas(entityType, entity.id), api.listNotes(entityType, entity.id),
    ]);
    if (!next) return;
    current = next;
    log = nextLog;
    notes = nextNotes;
    keepingParamFocus(container, () => sync(next));
  }

  async function elements() {
    await styles.refresh();
    refreshSheet();
  }
  elements().catch((err) => win.alert(`Failed to load elements: ${err.message}`));
  api.listNotes(entityType, entity.id).then((rows) => { notes = rows; refreshSheet(); })
    .catch((err) => win.alert(`Failed to load notes: ${err.message}`));

  function design(files) {
    for (const f of frames.values()) if (files.includes(f.file)) f.reload();
  }

  return { design, data, elements, dispose() {
    for (const l of lanes) l.finish(); // the drop is saved even if the view goes mid-glide
    for (const l of lanes) l.stop();
    unbindKeys();
    canvas.dispose();
  } };
}

// views/entities.js — #/screens, #/flows: every entity as a tile on
// the pan/zoom board. A click opens the entity's board; the overflow menu carries
// the other actions (board/entity-actions.js).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { gridLayout, gridSlotAt } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";
import { createTile, entityThumb } from "/ui/js/board/tiles.js";
import { laneOfFile } from "/ui/js/board/view-url.js";

const HELP = [
  ["/", "Find"],
  ["F", "Fit all tiles"],
  ["1", "Actual size (selected tile, or centre)"],
  ["- =", "Zoom out / in"],
  ["Esc", "Close help, then fit"],
  ["?", "Show / hide this help"],
  "sep",
  ["Click", "Open the board"],
  ["Drag tile", "Reorder"],
  ["Drag background", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll", "Zoom at the pointer"],
];

// Same query as the canvas's phone layout: a one-finger drag pans there, so tiles do not reorder.
const PHONE_QUERY = "(max-width: 600px)";
const KIND = { screen: "screens", flow: "flows" };
const LIST = { screen: "listScreens", flow: "listFlows" };
const EXAMPLE = {
  screen: 'drift screens add --name "Home"',
  flow: 'drift flows add --name "Sign up"',
};

const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const metaOf = (e) => (e.steps ? count(e.steps.length, "step") : count(e.variants.length, "variant"));
// A flow has no file of its own: its tile shows its first step's screen.
const fileOf = (e) => (e.steps ? (e.steps[0]?.selected_file ?? null) : e.selected_file);
// A screen's thumbnail is laid out at its selected variant's screen type size; a flow's (no lanes in
// the list payload) falls back to the desktop default.
const sizeOf = (e) => (e.lanes ? laneOfFile(e, fileOf(e)) : null);
const sizeKey = (e) => { const s = sizeOf(e); return s ? `${s.width}x${s.height}` : ""; };
const fieldsOf = (e) => ({ title: e.name, status: e.status, needsReview: Boolean(e.needs_review), meta: metaOf(e) });

export function entityListView(entityType, label) {
  return async function render(container, { api, keymap, navigate }) {
    container.classList.add("main-board");
    const emptyNote = h("div", { class: "board-empty-hint" }, [
      h("h2", {}, `No ${label.toLowerCase()} yet`),
      h("p", {}, "Create the first one from the terminal."),
      h("code", { "data-canvas-ignore": "" }, EXAMPLE[entityType]),
    ]);
    const tiles = new Map(); // item id -> { tile, file, entity, rect }
    let order = []; // entity ids, in saved list order (the order the tiles sit in the grid)
    let lift = null; // while a tile is dragged: {id, entityId, from, slot, dx, dy}
    let saving = 0; // order saves in flight
    let stale = false; // a live refresh arrived while dragging or saving
    const itemId = (entityId) => `${entityType}:${entityId}`;
    const fetchList = async () => api[LIST[entityType]]();

    const phone = window.matchMedia(PHONE_QUERY).matches;
    const canvas = createCanvas(container, {
      keymap, help: HELP, emptyNote,
      onPick: (id) => navigate(entityType, { id: Number(id.split(":")[1]) }),
      dragItems: phone ? null : { start: liftStart, move: liftMove, end: liftEnd },
    });

    function tileFor(e) {
      const id = itemId(e.id);
      const old = tiles.get(id);
      if (old && old.file === fileOf(e) && old.size === sizeKey(e)) {
        old.entity = e;
        old.tile.update(fieldsOf(e));
        return old.tile;
      }
      const rec = { file: fileOf(e), size: sizeKey(e), entity: e, rect: null };
      rec.tile = createTile({
        id, ...fieldsOf(e), thumb: entityThumb(fileOf(e), e.steps && !e.steps.length ? "no steps" : "no variant", sizeOf(e)),
        // Reads rec.entity at click time: data() swaps in the fresh entity.
        onMore: (anchor) => openMenu({ anchor, keymap, items: entityActions(entityType, rec.entity, { api, navigate, onBoard: false }) }),
      });
      rec.tile.rect = () => rec.rect;
      tiles.set(id, rec);
      return rec.tile;
    }

    // Every tile at its grid slot; the lifted tile (if any) follows the pointer instead.
    function layout(slotOrder) {
      const rects = gridLayout(slotOrder.length);
      slotOrder.forEach((entityId, i) => { tiles.get(itemId(entityId)).rect = rects[i]; });
      if (lift) {
        const base = gridLayout(order.length)[lift.from];
        tiles.get(lift.id).rect = {
          x0: base.x0 + lift.dx, y0: base.y0 + lift.dy, x1: base.x1 + lift.dx, y1: base.y1 + lift.dy,
        };
      }
      canvas.setItems(slotOrder.map((entityId) => tiles.get(itemId(entityId)).tile));
    }

    function show(list) {
      const items = list.map(tileFor);
      const ids = new Set(items.map((t) => t.id));
      for (const id of tiles.keys()) if (!ids.has(id)) tiles.delete(id);
      order = list.map((e) => e.id);
      layout(order);
    }

    // The order the grid shows while dragging: the lifted tile moved to the slot under its centre.
    function liftedOrder() {
      const rest = order.filter((entityId) => entityId !== lift.entityId);
      const base = gridLayout(order.length)[lift.from];
      const cx = (base.x0 + base.x1) / 2 + lift.dx;
      const cy = (base.y0 + base.y1) / 2 + lift.dy;
      lift.slot = gridSlotAt(cx, cy, order.length);
      rest.splice(lift.slot, 0, lift.entityId);
      return rest;
    }

    function liftStart(id) {
      const entityId = Number(id.split(":")[1]);
      lift = { id, entityId, from: order.indexOf(entityId), slot: order.indexOf(entityId), dx: 0, dy: 0 };
      tiles.get(id).tile.el.classList.add("lifted");
    }

    function liftMove(id, dx, dy) {
      if (!lift) return;
      lift.dx = dx;
      lift.dy = dy;
      layout(liftedOrder());
    }

    function liftEnd() {
      if (!lift) return;
      const done = lift;
      const next = liftedOrder();
      lift = null;
      tiles.get(done.id).tile.el.classList.remove("lifted");
      const previous = order;
      order = next;
      layout(order);
      if (next.every((entityId, i) => entityId === previous[i])) return refreshIfStale();
      saveOrder(previous, next);
    }

    async function saveOrder(previous, next) {
      saving += 1;
      try {
        await api.saveListOrder(KIND[entityType], next);
      } catch (err) {
        order = previous;
        layout(order);
        window.alert(`Failed to save the order: ${err.message}`);
      } finally {
        saving -= 1;
      }
      await refreshIfStale();
    }

    async function refreshIfStale() {
      if (!stale || lift || saving) return;
      stale = false;
      await refresh();
    }

    // A live refresh never lands mid-drag or mid-save: it would put the old order back.
    async function refresh() {
      if (lift || saving) {
        stale = true;
        return;
      }
      const list = await fetchList();
      if (lift || saving) {
        stale = true;
        return;
      }
      show(list);
    }

    show(await fetchList());

    return {
      data: refresh,
      design(files) {
        for (const { tile, file } of tiles.values()) {
          const frame = tile.el.querySelector("iframe");
          if (frame && files.includes(file)) frame.src = frame.src;
        }
      },
      dispose: canvas.dispose,
    };
  };
}

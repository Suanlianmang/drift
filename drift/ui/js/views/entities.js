// views/entities.js — #/screens, #/components, #/flows: every entity as a tile on
// the pan/zoom board. A click opens the entity's board; the overflow menu carries
// the other actions (board/entity-actions.js).

import { h } from "/ui/js/dom.js";
import { createCanvas } from "/ui/js/board/canvas.js";
import { entityActions } from "/ui/js/board/entity-actions.js";
import { gridLayout } from "/ui/js/board/layout.js";
import { openMenu } from "/ui/js/board/menu.js";
import { createTile, entityThumb } from "/ui/js/board/tiles.js";

const HELP = [
  ["F", "Fit all tiles"],
  ["Esc", "Close help, then fit"],
  ["Click", "Open the board"],
  ["Drag", "Pan the canvas"],
  ["Scroll", "Pan"],
  ["Ctrl/Cmd + scroll", "Zoom at the pointer"],
];

const LIST = { screen: "listScreens", component: "listComponents", flow: "listFlows" };
const EXAMPLE = {
  screen: 'drift screens add --name "Home"',
  component: 'drift components add --name "Button"',
  flow: 'drift flows add --name "Sign up"',
};

const metaOf = (e) => `${e.variants.length} variant${e.variants.length === 1 ? "" : "s"}`;
const fieldsOf = (e) => ({ title: e.name, status: e.status, needsReview: Boolean(e.needs_review), meta: metaOf(e) });

export function entityListView(entityType, label) {
  return async function render(container, { api, keymap, navigate }) {
    container.classList.add("main-board");
    const emptyNote = h("div", { class: "board-empty-hint" }, [
      h("h2", {}, `No ${label.toLowerCase()} yet`),
      h("p", {}, "Create the first one from the terminal."),
      h("code", { "data-canvas-ignore": "" }, EXAMPLE[entityType]),
    ]);
    const canvas = createCanvas(container, {
      keymap, help: HELP, emptyNote, focusable: false,
      onPick: (id) => navigate(entityType, { id: Number(id.split(":")[1]) }),
    });
    const tiles = new Map(); // item id -> { tile, file, entity }
    const fetchList = async () => (await api[LIST[entityType]]()).slice().sort((a, b) => a.id - b.id);

    function tileFor(e, rect) {
      const id = `${entityType}:${e.id}`;
      const old = tiles.get(id);
      if (old && old.file === e.selected_file) {
        old.entity = e;
        old.tile.update(fieldsOf(e));
        old.tile.rect = () => rect;
        return old.tile;
      }
      const rec = { file: e.selected_file, entity: e };
      rec.tile = createTile({
        id, ...fieldsOf(e), thumb: entityThumb(e.selected_file),
        // Reads rec.entity at click time: data() swaps in the fresh entity.
        onMore: (anchor) => openMenu({ anchor, keymap, items: entityActions(entityType, rec.entity, { api, navigate, onBoard: false }) }),
      });
      rec.tile.rect = () => rect;
      tiles.set(id, rec);
      return rec.tile;
    }

    function show(list) {
      const rects = gridLayout(list.length);
      const items = list.map((e, i) => tileFor(e, rects[i]));
      const ids = new Set(items.map((t) => t.id));
      for (const id of tiles.keys()) if (!ids.has(id)) tiles.delete(id);
      canvas.setItems(items);
    }

    show(await fetchList());

    return {
      data: async () => show(await fetchList()),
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

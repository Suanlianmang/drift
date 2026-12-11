// views/entity-detail.js — #/screen, #/component, #/flow: one entity's detail
// page. The full-viewport variant board (board/board.js) carries the variants,
// the floating inspector and the decision log (d-051).

import { createBoard } from "/ui/js/board/board.js";
import { h } from "/ui/js/dom.js";

// Small floating way out of the board until the top pill nav exists.
function exitLink(entityType) {
  return h("a", { class: "board-exit", href: `#/${entityType}s`, title: "All " + entityType + "s" }, `\u2190 ${entityType[0].toUpperCase()}${entityType.slice(1)}s`);
}

export function entityDetailView(entityType, label) {
  return async function render(container, { api, params, rerender, keymap }) {
    container.classList.add("main-board");
    container.appendChild(exitLink(entityType));
    const id = Number(params.id);
    if (!id) {
      container.appendChild(h("div", { class: "empty-state" }, `No ${entityType} id given.`));
      return;
    }

    const [entity, deltas] = await Promise.all([
      api.getEntity(entityType, id),
      api.entityDeltas(entityType, id),
    ]);
    if (!entity) {
      container.appendChild(h("div", { class: "empty-state" }, `${label} #${id} not found.`));
      return;
    }

    return createBoard(container, { entityType, entity, deltas, api, keymap, rerender });
  };
}

// views/entity-detail.js — #/screen, #/component, #/flow: one entity's detail
// page. A header (name, status) over the variant board (board/board.js), which
// carries the variants, the inspector and the decision log (d-051).

import { createBoard } from "/ui/js/board/board.js";
import { h } from "/ui/js/dom.js";

function entityHeader(entity) {
  return h("div", { class: "board-header" }, [
    h("span", { class: "board-title" }, entity.name),
    h("span", { class: `badge status-${entity.status}` }, entity.status),
  ]);
}

export function entityDetailView(entityType, label) {
  return async function render(container, { api, params, rerender, keymap }) {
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

    container.classList.add("main-board");
    container.appendChild(entityHeader(entity));
    return createBoard(container, { entityType, entity, deltas, api, keymap, rerender });
  };
}

// views/entity-detail.js — #/screen, #/flow: one entity's detail page. A screen gets the
// full-viewport variant board (board/board.js) with the side sheet carrying the entity info and
// the decision log (d-051); a flow gets its steps board (board/flow.js). Components and elements
// have no detail page: each tab is one board (views/components.js, views/elements.js).

import { createBoard } from "/ui/js/board/board.js";
import { createFlowBoard } from "/ui/js/board/flow.js";
import { h } from "/ui/js/dom.js";

export function entityDetailView(entityType, label) {
  return async function render(container, { api, params, rerender, keymap, navigate }) {
    container.classList.add("main-board");
    const id = Number(params.id);
    if (!id) {
      container.appendChild(h("div", { class: "empty-state" }, `No ${entityType} id given.`));
      return;
    }

    // Screens list their parent and children by id; the sheet's Structure section needs the names.
    const [entity, deltas, screens] = await Promise.all([
      api.getEntity(entityType, id),
      api.entityDeltas(entityType, id),
      entityType === "screen" ? api.listScreens() : [],
    ]);
    if (!entity) {
      container.appendChild(h("div", { class: "empty-state" }, `${label} #${id} not found.`));
      return;
    }

    const create = entityType === "flow" ? createFlowBoard : createBoard;
    const screenNames = new Map(screens.map((s) => [s.id, s.name]));
    return create(container, { entityType, entity, deltas, screenNames, api, keymap, rerender, navigate });
  };
}

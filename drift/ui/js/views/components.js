// views/components.js — #/components: every component as a lane on one board (board/components-board.js).
// #/components?focus=N opens component N's sheet and fits its lane; #/component?id=N redirects here.

import { createComponentsBoard, loadComponentLogs } from "/ui/js/board/components-board.js";

export async function componentsView(container, { api, params, keymap, rerender, navigate }) {
  container.classList.add("main-board");
  const components = await api.listComponents();
  const logs = await loadComponentLogs(api, components);
  const focus = Number(params.focus) || null;
  return createComponentsBoard(container, { components, logs, focus, api, keymap, rerender, navigate });
}

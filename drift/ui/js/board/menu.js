// board/menu.js — a floating action menu under (or, without room, above) an anchor button. One at a time.
// Esc closes it before the board's own Esc ladder runs (keymap scope "menu").

import { h } from "/ui/js/dom.js";

let openNow = null;

function rowNode(item, onPick) {
  if (item === "sep") return h("hr");
  if (item.group) return h("div", { class: "menu-grp" }, item.group);
  const hint = item.current ? "current" : item.hint;
  return h("button", {
    type: "button",
    class: item.danger ? "danger" : null,
    disabled: item.disabled || item.current,
    "data-action": item.key,
    onclick: () => onPick(item),
  }, [item.label, hint ? h("kbd", {}, hint) : null]);
}

export function openMenu({ anchor, keymap, items, win = window }) {
  openNow?.close();
  const doc = win.document;
  const menu = h("div", { class: "board-menu", role: "menu" });
  doc.body.appendChild(menu);

  function render(rows) {
    menu.replaceChildren(...rows.map((item) => rowNode(item, pick)));
    const a = anchor.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(win.innerWidth - menu.offsetWidth - 8, a.left))}px`;
    // Under the anchor when it fits, else above it (a pill at the bottom edge), never over the anchor.
    const below = a.bottom + 6;
    const fits = below + menu.offsetHeight <= win.innerHeight - 8;
    menu.style.top = `${fits ? below : Math.max(8, a.top - 6 - menu.offsetHeight)}px`;
  }

  async function pick(item) {
    if (item.submenu) {
      render(await item.submenu());
      return;
    }
    close();
    await item.action();
  }

  function onOutside(e) {
    if (!menu.contains(e.target)) close();
  }

  const unbind = keymap.bind({ Escape: () => close() }, "menu");
  doc.addEventListener("pointerdown", onOutside, true);
  anchor.classList.add("open");

  function close() {
    if (openNow !== handle) return;
    openNow = null;
    unbind();
    doc.removeEventListener("pointerdown", onOutside, true);
    anchor.classList.remove("open");
    menu.remove();
  }

  const handle = { close };
  openNow = handle;
  render(items);
  return handle;
}

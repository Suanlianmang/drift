// board/variant-styles.js — the Styles section of a live variant's sheet (components board): the
// elements the variant's page uses (its [data-drift] keys, read from the loaded frame), each with its
// params editable in place. Typing paints the typed values into every frame on the board at once (a
// <style> after elements.css, same selector, so it wins) with no network cost; committing (change)
// sends one PATCH. The server's "elements" event then reloads elements.css everywhere, and refresh()
// drops the drafts the server now holds. A page that uses more than COLLAPSE_OVER elements shows each
// element's group collapsed (its name toggles it), so a whole screen's list stays scannable.

import { h } from "/ui/js/dom.js";
import { sheetSection } from "/ui/js/board/inspector-parts.js";

const STYLE_ID = "drift-style-drafts";
const COLLAPSE_OVER = 5;

const cssString = (value) => value.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/[\n\r]/g, "");

// frames(): every live frame on the board ({iframe, measure}). onError(message): a failed save.
export function createVariantStyles({ api, frames, onError }) {
  let elements = new Map(); // key -> element {id, key, params}
  const drafts = new Map(); // key -> {param: typed value}
  const loaded = new WeakSet(); // frames whose page has loaded (their keys can be read)
  const opened = new Set(); // element keys the user expanded (kept across sheet rebuilds)

  function draftCss() {
    return [...drafts].map(([key, params]) => {
      const decls = Object.entries(params).map(([n, v]) => `--${n}: ${v};`).join(" ");
      return `[data-drift="${cssString(key)}"] { ${decls} }`;
    }).join("\n");
  }

  // Put the drafts into one frame's page; a frame whose size follows its content is measured again.
  function paint(frame) {
    const doc = frame.iframe?.contentDocument;
    if (!doc || !doc.head) return;
    let style = doc.getElementById(STYLE_ID);
    if (!style) {
      style = doc.createElement("style");
      style.id = STYLE_ID;
    }
    doc.head.appendChild(style); // last in <head>, after the injected elements.css link
    style.textContent = draftCss();
    frame.measure?.();
  }

  const paintAll = () => { for (const f of frames()) if (loaded.has(f)) paint(f); };

  // Called on every load of a frame's page (first load and live reloads).
  function loadedFrame(frame) {
    loaded.add(frame);
    if (drafts.size) paint(frame);
  }

  // The element keys the frame's page uses, in page order; null while the page is still loading.
  function usedKeys(frame) {
    const doc = frame.iframe?.contentDocument;
    if (!loaded.has(frame) || !doc) return null;
    return [...new Set([...doc.querySelectorAll("[data-drift]")].map((el) => el.getAttribute("data-drift")))];
  }

  const valueOf = (el, name) => drafts.get(el.key)?.[name] ?? el.params[name] ?? "";

  function type(el, name, value) {
    drafts.set(el.key, { ...drafts.get(el.key), [name]: value });
    paintAll();
  }

  async function commit(el, name, value) {
    try {
      await api.patchElementParams(el.id, { [name]: value });
    } catch (err) {
      const d = drafts.get(el.key);
      if (d) delete d[name];
      paintAll();
      onError(`Failed to save ${el.key} ${name}: ${err.message}`);
    }
  }

  function paramRow(el, name) {
    return h("div", { class: "param-row" }, [
      h("span", { class: "name" }, name),
      h("input", {
        value: valueOf(el, name), "data-element": el.key, "data-param": name, spellcheck: false,
        oninput: (e) => type(el, name, e.target.value),
        onchange: (e) => commit(el, name, e.target.value),
      }),
    ]);
  }

  function block(el, collapsible) {
    const names = Object.keys(el.params);
    const rows = names.length ? names.map((n) => paramRow(el, n)) : [h("div", { class: "card-meta" }, "No params yet.")];
    if (!collapsible) {
      return h("div", { class: "style-element" }, [
        h("a", { class: "style-key", href: `#/elements?key=${encodeURIComponent(el.key)}` }, el.key),
        ...rows,
      ]);
    }
    const group = h("div", { class: "style-element collapsible" }, []);
    const toggle = h("button", {
      class: "style-key style-toggle", type: "button", "aria-expanded": String(opened.has(el.key)),
      onclick: () => {
        if (opened.has(el.key)) opened.delete(el.key); else opened.add(el.key);
        group.classList.toggle("open", opened.has(el.key));
        toggle.setAttribute("aria-expanded", String(opened.has(el.key)));
      },
    }, el.key);
    group.classList.toggle("open", opened.has(el.key));
    group.append(toggle, ...rows);
    return group;
  }

  function section(frame) {
    const keys = usedKeys(frame);
    if (keys === null) return sheetSection("Styles", h("div", { class: "card-meta" }, "Loading\u2026"));
    const used = keys.map((k) => elements.get(k)).filter(Boolean);
    if (!used.length) return sheetSection("Styles", h("div", { class: "card-meta" }, "This variant uses no elements."));
    return sheetSection(`Styles \u00b7 ${used.length}`, ...used.map((el) => block(el, used.length > COLLAPSE_OVER)));
  }

  // Reload the element list; drop each draft value the server now holds, then repaint.
  async function refresh() {
    const list = await api.listElements();
    elements = new Map(list.map((el) => [el.key, el]));
    for (const [key, params] of [...drafts]) {
      const saved = elements.get(key)?.params || {};
      for (const name of Object.keys(params)) if (saved[name] === params[name]) delete params[name];
      if (!Object.keys(params).length) drafts.delete(key);
    }
    paintAll();
  }

  return { section, loadedFrame, refresh };
}

// Rebuild a sheet without losing the param input being typed in (and its caret).
export function keepingParamFocus(root, rebuild) {
  const active = root.ownerDocument.activeElement;
  const key = active?.dataset?.element;
  const name = active?.dataset?.param;
  const caret = key ? [active.selectionStart, active.selectionEnd] : null;
  rebuild();
  if (!key) return;
  const input = root.querySelector(`input[data-element="${CSS.escape(key)}"][data-param="${CSS.escape(name)}"]`);
  if (!input) return;
  input.focus();
  try { input.setSelectionRange(...caret); } catch (_err) { /* not a text input */ }
}

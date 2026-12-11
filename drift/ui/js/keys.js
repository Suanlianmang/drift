// keys.js — one shared keymap. main.js owns the instance and the single
// document keydown listener; views bind chords and get an unbind fn back.

const NON_TEXT_INPUTS = new Set(["button", "submit", "reset", "checkbox", "radio", "range", "color", "file", "image"]);

// Tag and properties only, never instanceof: works for nodes in same-origin iframes.
export function isTextTarget(el) {
  if (!el) return false;
  if (el.tagName === "TEXTAREA" || el.tagName === "SELECT") return true;
  if (el.tagName === "INPUT") return !NON_TEXT_INPUTS.has(String(el.type || "text").toLowerCase());
  return Boolean(el.isContentEditable);
}

export function normalizeKey(e) {
  const digit = /^Digit([0-9])$/.exec(e.code || "");
  const base = digit ? digit[1] : (e.key.length === 1 ? e.key.toLowerCase() : e.key);
  return [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.metaKey && "Meta", e.shiftKey && "Shift"]
    .filter(Boolean).concat(base).join("+");
}

export function createKeymap() {
  const stack = [];

  function bind(map, scope) {
    if (!scope) throw new Error("scope must not be empty");
    const entry = { map, scope };
    stack.push(entry);
    return () => {
      const i = stack.indexOf(entry);
      if (i >= 0) stack.splice(i, 1);
    };
  }

  function handle(e) {
    if (isTextTarget(e.target) || e.defaultPrevented) return false;
    const chord = normalizeKey(e);
    for (let i = stack.length - 1; i >= 0; i--) {
      const fn = stack[i].map[chord];
      if (fn) {
        fn(e);
        e.preventDefault();
        return true;
      }
    }
    return false;
  }

  return { bind, handle };
}

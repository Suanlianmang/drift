// board/variant-sheet.js — the side-sheet pieces for one variant, shared by the
// screens board (board.js) and the components board (components-board.js): the
// selected variant's sheet, the Variants rows, the Select action and the Keep / Revise / Drop verdict.

import { h } from "/ui/js/dom.js";
import { externalIcon } from "/ui/js/icons.js";
import { VERDICT_WORD } from "/ui/js/board/frame.js";
import { factList, sheetSection } from "/ui/js/board/inspector-parts.js";

// Phone sheet header (mock phone-board .hd): name, "Chosen · <where>", Select / Chosen ✓ and, when
// the board can open a variant, Open ↗. Hidden on desktop, where the sheet header carries the same.
function sheetHead({ caption, chosen, where, onSelect, onOpen }) {
  return h("div", { class: "sheet-head" }, [
    h("div", { class: "sh-ti" }, [
      h("b", {}, caption),
      h("span", {}, `${chosen ? "Chosen" : "Not chosen"}${where ? ` · ${where}` : ""}`),
    ]),
    chosen
      ? h("button", { class: "sh-btn sh-done", type: "button" }, "Chosen ✓")
      : h("button", { class: "sh-btn sh-main", type: "button", onclick: onSelect }, "Select"),
    onOpen ? h("button", { class: "sh-btn sh-open", type: "button", onclick: onOpen }, "Open ↗") : null,
  ]);
}

// The verdict buttons: the delta outcome each posts, and its label.
const VERDICTS = [["accepted", "Keep"], ["revised", "Revise"], ["rejected", "Drop"]];

// "Kept" / "Revise" / "Dropped" for a variant's latest verdict, or null when it has none.
const verdictWord = (variant) => (variant.verdict ? VERDICT_WORD[variant.verdict.outcome_type] || null : null);

// Keep / Revise / Drop. A click opens a one-line note (Enter or Save saves it, Esc cancels); the note
// is optional. locked (a finalised entity) disables the buttons. onVerdict(outcome, note) writes the delta Claude reads in `drift context`.
function verdictSection(variant, locked, onVerdict) {
  const current = variant.verdict;
  const form = h("div", { class: "verdict-form" });
  const buttons = VERDICTS.map(([outcome, label]) => h("button", {
    type: "button", class: `btn verdict-btn${current?.outcome_type === outcome ? " active" : ""}`, disabled: locked, onclick: () => openForm(outcome, label),
  }, label));

  function openForm(outcome, label) {
    const note = h("input", { type: "text", class: "verdict-note", placeholder: `${label}: why? (optional)`, "aria-label": "Verdict note", maxLength: 300 });
    const save = () => { form.replaceChildren(); onVerdict(outcome, note.value.trim()); };
    note.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation(); // the board's own Enter / Esc must not also fire
      if (e.key === "Enter") save();
      else form.replaceChildren();
    });
    form.replaceChildren(note, h("button", { type: "button", class: "btn primary", onclick: save }, "Save"));
    note.focus();
  }

  return sheetSection("Verdict", h("div", { class: "verdict-buttons" }, buttons), form,
    current?.reason ? h("div", { class: "card-meta" }, `${verdictWord(variant)}: ${current.reason}`) : null);
}

// The selected variant's sheet. `where` is the lane it sits in ("desktop 1280×800") or null;
// `onOpen` null leaves the open-in-new-tab button out; `sections` follow About. On a phone the body
// opens with sheetHead and the sheet header hides.
export function variantSheet({ variant, caption, chosen, where = null, onSelect, onOpen = null, onVerdict, locked, sections }) {
  const open = onOpen
    ? h("button", { type: "button", class: "sheet-btn", "data-tip": "Open in new tab", "data-key": "↵", "aria-label": "Open in new tab", onclick: onOpen }, externalIcon())
    : null;
  const about = [["Rationale", variant.rationale]].filter(([, text]) => text);
  return {
    title: caption,
    subtitle: [variant.file, where].filter(Boolean).join(" · "),
    chips: [chosen ? h("span", { class: "sheet-chip chosen" }, "Chosen") : null],
    tools: [chosen ? null : h("button", { type: "button", class: "btn", onclick: onSelect }, "Select"), open].filter(Boolean),
    sections: [
      h("div", { class: "inspector-section sheet-phone" }, sheetHead({ caption, chosen, where, onSelect, onOpen })),
      about.length ? sheetSection("About", factList(about)) : null,
      verdictSection(variant, locked, onVerdict),
      ...sections,
    ],
  };
}

// One row per variant: caption, Chosen badge, optional meta text. A click calls onPick(variant).
export function variantsSection({ variants, caption, selectedFile, meta, onPick }) {
  const rows = variants.map((v) => {
    const text = meta(v);
    return h("button", { type: "button", class: "sheet-row", onclick: () => onPick(v) }, [
      h("span", {}, caption(v)),
      v.file === selectedFile ? h("span", { class: "sheet-chip chosen" }, "Chosen") : null,
      verdictWord(v) ? h("span", { class: `sheet-chip verdict ${v.verdict.outcome_type}` }, verdictWord(v)) : null,
      text ? h("span", { class: "meta" }, text) : null,
    ]);
  });
  return sheetSection(`Variants · ${variants.length}`, ...rows);
}

// Select a variant. Success broadcasts an SSE "reload" that the board's data() patches in; a failure
// alerts and calls rerender() to put the board back as the server has it.
export async function chooseVariant(api, variant, { win, rerender }) {
  try {
    await api.selectVariant(variant.id);
  } catch (err) {
    win.alert(`Failed to select variant: ${err.message}`);
    await rerender();
  }
}

// Save a verdict. Success broadcasts an SSE "reload" that the board's data() patches in; a failure
// alerts and calls rerender() to put the board back as the server has it.
export async function saveVerdict(api, variant, outcome, note, { win, rerender }) {
  try {
    await api.addVerdict(variant.id, outcome, note);
  } catch (err) {
    win.alert(`Failed to save verdict: ${err.message}`);
    await rerender();
  }
}

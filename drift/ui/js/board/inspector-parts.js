// board/inspector-parts.js — side-sheet pieces shared by the variant board, the
// flow board and the element board. Each inspector(selId) returns
// {title, chips, tools, sections}: canvas.js wraps them in the sheet shell (header
// with the close button, scrolling body). Here: the entity header, the About
// and Structure sections, and the decision log.

import { h } from "/ui/js/dom.js";
import { VERDICT_WORD } from "/ui/js/board/frame.js";
import { statusMark } from "/ui/js/board/tiles.js";
import { checkIcon, dotsIcon } from "/ui/js/icons.js";

export function sheetSection(title, ...children) {
  return h("div", { class: "inspector-section" }, [h("div", { class: "section-title" }, title), ...children.filter(Boolean)]);
}

export function factList(rows) {
  return h("dl", { class: "inspector-facts" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
}

// "2026-12-12 08:39:57" -> "Dec 12", or "Dec 12, 2025" for another year than the current one.
function shortDate(stamp) {
  const [year, month, day] = stamp.slice(0, 10).split("-").map(Number);
  const date = new Date(year, month - 1, day);
  const withYear = year !== new Date().getFullYear();
  return date.toLocaleDateString("en-US", withYear ? { month: "short", day: "numeric", year: "numeric" } : { month: "short", day: "numeric" });
}

// The board's own deltas read as sentences: "v2 kept: note", "Chosen v2", "Status exploring → approved".
function boardDeltaText(delta) {
  if (delta.type === "verdict") return `${delta.target} ${(VERDICT_WORD[delta.outcome_type] || "").toLowerCase()}${delta.reason ? `: ${delta.reason}` : ""}`;
  if (delta.type === "chosen") return `Chosen ${delta.target}`;
  if (delta.type === "status") return `Status ${delta.from_val} \u2192 ${delta.to_val}${delta.reason ? `: ${delta.reason}` : ""}`;
  if (delta.type === "review") return delta.to_val === "marked" ? "Marked needs review" : "Cleared needs review";
  return null;
}

function deltaRow(delta) {
  const description = boardDeltaText(delta) || delta.reason
    || [delta.target, delta.from_val && delta.to_val ? `${delta.from_val} → ${delta.to_val}` : null].filter(Boolean).join(": ")
    || delta.type;
  return h("div", { class: "delta-row" }, [
    h("span", { class: "delta-time" }, shortDate(delta.created_at)),
    h("span", {}, description),
  ]);
}

const openConditionCount = (entity) => (entity.conditions || []).filter((c) => c.status === "open").length;

// Header of the entity-level card: name, status, "needs review", and the ⋯ actions button.
export function entityHead(entity, { onMore }) {
  const open = openConditionCount(entity);
  const more = h("button", { type: "button", class: "sheet-btn", "data-tip": "More actions", "aria-label": "More actions", onclick: () => onMore(more) }, dotsIcon());
  return {
    title: entity.name,
    chips: [
      statusMark(entity.status),
      entity.needs_review ? h("span", { class: "rv" }, "needs review") : null,
      open > 0 ? h("span", { class: "rv" }, `${open} open condition${open === 1 ? "" : "s"}`) : null,
    ],
    tools: [more],
  };
}

export function aboutSection(entity) {
  const rows = [
    ["Description", entity.description], ["Hypothesis", entity.hypothesis],
    ["Focus", entity.focus], ["Context", entity.context], ["Rationale", entity.rationale],
  ].filter(([, v]) => v);
  return rows.length ? sheetSection("About", factList(rows)) : null;
}

// One row per approval condition: "#7" + the text (open), or "Resolved: text — note" / "Waived: text".
function conditionRow(condition) {
  const word = { resolved: "Resolved", waived: "Waived" }[condition.status];
  const text = word ? `${word}: ${condition.text}${condition.note ? ` \u2014 ${condition.note}` : ""}` : condition.text;
  return h("div", { class: "delta-row" }, [h("span", { class: "delta-time" }, `#${condition.id}`), h("span", {}, text)]);
}

export function conditionsSection(entity) {
  const conditions = entity.conditions || [];
  if (!conditions.length) return null;
  return sheetSection(`Conditions \u00b7 ${openConditionCount(entity)} open`, h("div", { class: "delta-list" }, conditions.map(conditionRow)));
}

// A screen's components; a component's screens (used_in). Each name links to its board: a screen
// to #/screen?id=N, a component to its lane on #/components.
const screenLink = (id, name) => h("a", { class: "sheet-chip", href: `#/screen?id=${id}` }, name);
const componentLink = (id, name) => h("a", { class: "sheet-chip", href: `#/components?focus=${id}` }, name);
const chips = (links) => h("span", {}, links);

export function structureSection(entity) {
  const components = (entity.components || []).map((c) => componentLink(c.id, c.name));
  const usedIn = (entity.used_in || []).map((s) => screenLink(s.id, s.name));
  const rows = [
    components.length ? ["Components", chips(components)] : null,
    usedIn.length ? ["Used in", chips(usedIn)] : null,
  ].filter(Boolean);
  return rows.length ? sheetSection("Structure", factList(rows)) : null;
}

export function deltaLog(deltas) {
  return sheetSection(
    `Decision log · ${deltas.length}`,
    deltas.length
      ? h("div", { class: "delta-list" }, deltas.map(deltaRow))
      : h("div", { class: "card-meta" }, "No decisions logged yet."),
  );
}

// The Notes section: the entity's (or one variant's) notes oldest to newest, with the board's own
// verdict notes (verdict deltas that carry a reason) mixed in read-only, then an input. Enter saves.
// onAdd(body, kind, variantId) and onResolve(note, resolved) write through the API; variantId (when
// given) pre-tags a new note, and the caller has already narrowed notes and verdictDeltas to it.
// A half-typed note outlives the re-render an SSE reload causes: drafts live in DRAFTS, keyed by
// draftScope (entity) plus variant, and are emptied when the note is saved.
const DRAFTS = new Map();

export function notesSection(notes, verdictDeltas, { variantId = null, draftScope = "", onAdd, onResolve }) {
  const verdicts = verdictDeltas.filter((d) => d.type === "verdict" && d.reason).map((d) => ({ verdict: d }));
  const items = [...notes.map((note) => ({ note })), ...verdicts]
    .sort((a, b) => (a.note || a.verdict).created_at.localeCompare((b.note || b.verdict).created_at));
  const open = notes.filter((n) => !n.resolved_at).length;

  const draftKey = `${draftScope}:${variantId === null ? "entity" : variantId}`;
  const draft = DRAFTS.get(draftKey) || { text: "", kind: "review", focused: false, caret: 0 };
  let kind = draft.kind;
  const input = h("input", { type: "text", class: "note-input", placeholder: "Add a note", "aria-label": "Add a note", maxLength: 2000 });
  input.value = draft.text;
  const remember = () => {
    if (!input.isConnected) return; // a replaced input also loses focus; that must not clear the draft
    DRAFTS.set(draftKey, { text: input.value, kind, focused: document.activeElement === input, caret: input.selectionStart ?? input.value.length });
  };
  ["input", "keyup", "click", "focus", "blur"].forEach((type) => input.addEventListener(type, remember));
  if (draft.focused) {
    setTimeout(() => {
      if (!input.isConnected) return;
      input.focus();
      input.setSelectionRange(draft.caret, draft.caret);
    }, 0);
  }
  const KINDS = ["review", "handoff"];
  const kindButtons = KINDS.map((k) => h("button", {
    type: "button", class: `note-kind${k === kind ? " active" : ""}`, onclick: () => {
      kind = k;
      kindButtons.forEach((b, i) => b.classList.toggle("active", KINDS[i] === kind));
      remember();
    },
  }, k === "review" ? "Review" : "Handoff"));
  const save = () => {
    const body = input.value.trim();
    if (!body) return;
    input.value = "";
    remember(); // an empty draft: the text is gone, the kind and focus stay for the next note
    onAdd(body, kind, variantId);
  };
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    e.stopPropagation(); // the board's own Enter must not also fire
    save();
  });

  const list = items.length
    ? h("div", { class: "note-list" }, items.map((item) => (item.note ? noteRow(item.note, onResolve) : verdictRow(item.verdict))))
    : h("div", { class: "card-meta note-empty" }, "No notes yet.");
  const form = h("div", { class: "note-form" }, [
    input, h("div", { class: "note-kinds" }, kindButtons),
  ]);
  return sheetSection(`Notes · ${open} open`, list, form);
}

function noteRow(note, onResolve) {
  const resolved = Boolean(note.resolved_at);
  const toggle = h("button", {
    type: "button", class: `sheet-btn note-resolve${resolved ? " on" : ""}`, "aria-label": resolved ? "Reopen note" : "Resolve note",
    "data-tip": resolved ? "Reopen" : "Resolve", onclick: () => onResolve(note, !resolved),
  }, checkIcon());
  return h("div", { class: `note-row${resolved ? " resolved" : ""}` }, [
    h("div", { class: "note-meta" }, [
      h("span", { class: "note-author" }, note.author === "user" ? "You" : "Claude"),
      note.variant_label ? h("span", { class: "sheet-chip" }, note.variant_label) : null,
      h("span", { class: "sheet-chip note-chip" }, note.kind),
      h("span", { class: "delta-time" }, shortDate(note.created_at)),
      toggle,
    ]),
    h("div", { class: "note-body" }, note.body),
  ]);
}

function verdictRow(delta) {
  return h("div", { class: "note-row verdict" }, [
    h("div", { class: "note-meta" }, [
      h("span", { class: "note-author" }, "You"),
      h("span", { class: "sheet-chip" }, delta.target),
      h("span", { class: "sheet-chip note-chip" }, (VERDICT_WORD[delta.outcome_type] || "verdict").toLowerCase()),
      h("span", { class: "delta-time" }, shortDate(delta.created_at)),
    ]),
    h("div", { class: "note-body" }, delta.reason),
  ]);
}

// onAdd / onResolve for one entity: write the note, alert on failure. Success broadcasts an SSE
// "reload" that the board's data() patches in.
export function noteHandlers(api, entityType, entityId, win) {
  return {
    draftScope: `${entityType}:${entityId}`,
    onAdd: async (body, kind, variantId) => {
      try { await api.addNote(entityType, entityId, body, kind, variantId); } catch (err) { win.alert(`Failed to add note: ${err.message}`); }
    },
    onResolve: async (note, resolved) => {
      try { await api.setNoteResolved(note.id, resolved); } catch (err) { win.alert(`Failed to update note: ${err.message}`); }
    },
  };
}

// board/entity-actions.js — the actions an entity offers, as menu items. Shared by
// tile overflow menus and the board inspector's "More actions" button. No refresh
// after success: the server's SSE "reload" reaches the view's data() handler.

import { h } from "/ui/js/dom.js";
import { laneOfFile, openUrl } from "/ui/js/board/view-url.js";

const STATUSES = ["exploring", "approved", "finalised"];

// The approval form: why this design won, and, when approving, optional approval conditions (one
// per line: what the approval does not cover yet; open ones block finalising). Resolves
// {rationale, conditions}, or null when cancelled. The rationale is prefilled from the entity;
// Approve stays disabled while it is empty (the drift skill requires one). The server accepts
// conditions only together with status approved, so finalising shows no conditions field.
function askApproval(win, { type, status, rationale }) {
  return new Promise((resolve) => {
    const why = h("textarea", { class: "approval-input", rows: 2, "aria-label": "Rationale", placeholder: `Why did this ${type} win?` });
    why.value = rationale || "";
    const withConditions = status === "approved";
    const conditions = h("textarea", {
      class: "approval-input", rows: 3, "aria-label": "Conditions", placeholder: "Conditions, one per line (optional)\ne.g. desktop only, mobile TBD",
    });
    const confirm = h("button", { type: "button", class: "btn primary" }, status === "finalised" ? "Finalise" : "Approve");
    const cancel = h("button", { type: "button", class: "btn" }, "Cancel");
    const card = h("div", { class: "approval-card", role: "dialog", "aria-label": `Mark ${type} ${status}` }, [
      h("div", { class: "approval-title" }, `Mark ${status}`),
      h("label", { class: "approval-label" }, ["Rationale", why]),
      ...(withConditions ? [h("label", { class: "approval-label" }, ["Conditions", conditions])] : []),
      h("div", { class: "approval-actions" }, [cancel, confirm]),
    ]);
    const scrim = h("div", { class: "approval-scrim" }, card);

    const sync = () => { confirm.disabled = !why.value.trim(); };
    const close = (value) => { scrim.remove(); resolve(value); };
    const submit = () => {
      if (confirm.disabled) return;
      close({ rationale: why.value.trim(), conditions: withConditions ? conditions.value.split("\n").map((l) => l.trim()).filter(Boolean) : [] });
    };
    why.addEventListener("input", sync);
    cancel.addEventListener("click", () => close(null));
    confirm.addEventListener("click", submit);
    scrim.addEventListener("pointerdown", (e) => { if (e.target === scrim) close(null); });
    scrim.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" && !(e.key === "Enter" && (e.metaKey || e.ctrlKey))) return;
      e.preventDefault();
      e.stopPropagation(); // the board's own Esc / Enter must not also fire
      if (e.key === "Escape") close(null);
      else submit();
    });
    sync();
    win.document.body.appendChild(scrim);
    why.focus();
  });
}

export function entityActions(type, entity, { api, win = window, navigate, onBoard }) {
  const { id, name } = entity;

  // Wraps an action so every failure becomes one alert naming the verb.
  const attempt = (verb, fn) => async () => {
    try {
      await fn();
    } catch (err) {
      win.alert(`Failed to ${verb}: ${err.message}`);
    }
  };

  // Approving needs a rationale (the drift skill); the approval form asks for it, plus approval conditions.
  async function setStatus(status) {
    const fields = { status };
    if (status !== "exploring") {
      const answer = await askApproval(win, { type, status, rationale: entity.rationale });
      if (!answer) return;
      fields.rationale = answer.rationale;
      if (answer.conditions.length) fields.conditions = answer.conditions;
    }
    await api.updateEntity(type, id, fields);
  }

  async function rename() {
    const next = win.prompt("Rename", name);
    const trimmed = next === null ? "" : next.trim();
    if (trimmed && trimmed !== name) await api.updateEntity(type, id, { name: trimmed });
  }

  async function describe() {
    const next = win.prompt("Description", entity.description || "");
    if (next !== null) await api.updateEntity(type, id, { description: next });
  }

  async function remove() {
    if (!win.confirm(`Delete ${type} "${name}" and its ${type === "flow" ? "steps" : "variants"}?`)) return;
    await api.deleteEntity(type, id);
    if (onBoard) navigate(`${type}s`);
  }

  const safeRows = (fn, verb) => async () => {
    try {
      return await fn();
    } catch (err) {
      win.alert(`Failed to ${verb}: ${err.message}`);
      return [];
    }
  };

  const items = [];
  if (!onBoard) items.push({ label: "Open board", key: "open", action: () => navigate(type, { id }) });
  items.push(
    type === "flow"
      ? {
        label: "Play", key: "play", hint: "new tab", disabled: !(entity.steps || []).length,
        action: () => win.open(`/ui/play.html?flow=${id}`, "_blank", "noopener"),
      }
      : {
        label: "View selected file", key: "view", hint: "new tab", disabled: !entity.selected_file,
        action: () => win.open(openUrl(entity.selected_file, laneOfFile(entity, entity.selected_file)), "_blank", "noopener"),
      },
    "sep",
    { label: "Rename", key: "rename", action: attempt("rename", rename) },
    { label: "Edit description", key: "description", action: attempt("update description", describe) },
    "sep",
    { group: "Status" },
    ...STATUSES.map((s) => ({
      label: s[0].toUpperCase() + s.slice(1), key: `status:${s}`, current: entity.status === s,
      action: attempt("set status", () => setStatus(s)),
    })),
    "sep",
    {
      label: entity.needs_review ? "Clear needs-review" : "Mark needs review", key: "review",
      action: attempt("update review", () => api.updateEntity(type, id, { needs_review: entity.needs_review ? 0 : 1 })),
    },
    { label: "Delete", key: "delete", danger: true, action: attempt("delete", remove) },
  );
  return items.filter(Boolean);
}

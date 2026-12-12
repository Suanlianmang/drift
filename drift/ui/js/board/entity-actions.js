// board/entity-actions.js — the actions an entity offers, as menu items. Shared by
// tile overflow menus and the board inspector's "More actions" button. No refresh
// after success: the server's SSE "reload" reaches the view's data() handler.

const STATUSES = ["exploring", "approved", "finalised"];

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

  // Approving needs a rationale (drift.md); ask for it here instead of failing.
  async function setStatus(status) {
    const fields = { status };
    if (status !== "exploring" && !(entity.rationale || "").trim()) {
      const why = (win.prompt(`Why did this ${type} win?`, "") || "").trim();
      if (!why) return;
      fields.rationale = why;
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

  async function parentRows() {
    const others = (await api.listScreens()).filter((s) => s.id !== id);
    const rows = others.map((s) => ({
      label: s.name, key: `parent:${s.id}`, current: s.id === entity.parent_id,
      action: attempt("set parent", () => api.setScreenParent(id, s.id)),
    }));
    if (entity.parent_id) rows.push("sep", { label: "No parent", key: "parent:none", action: attempt("set parent", () => api.setScreenParent(id, null)) });
    return rows;
  }

  async function linkRows() {
    const linked = new Set((entity.used_in || []).map((s) => s.id));
    const free = (await api.listScreens()).filter((s) => !linked.has(s.id));
    return free.map((s) => ({ label: s.name, key: `link:${s.id}`, action: attempt("link screen", () => api.linkScreen(type, id, s.id)) }));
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
        action: () => win.open(`/design/${entity.selected_file}`, "_blank", "noopener"),
      },
    "sep",
    { label: "Rename", key: "rename", action: attempt("rename", rename) },
    { label: "Edit description", key: "description", action: attempt("update description", describe) },
    type === "screen" ? { label: "Set parent", key: "parent", submenu: safeRows(parentRows, "list screens") } : null,
    type === "component" ? { label: "Link a screen", key: "link", submenu: safeRows(linkRows, "list screens") } : null,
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

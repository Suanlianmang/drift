// api.js — thin fetch wrappers over /api/*.

async function request(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `${method} ${path} failed (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

export const api = {
  listScreens: () => request("GET", "/api/screens"),
  listComponents: () => request("GET", "/api/components"),
  listFlows: () => request("GET", "/api/flows"),

  // kind is plural ("screens" | "components" | "flows"); ids: every id of the kind, in list order.
  saveListOrder: (kind, ids) => request("PUT", `/api/${kind}/order`, { ids }),

  // entityType is singular: "screen" | "component" | "flow". The entity
  // GET already embeds a `variants` array (server/db/entities.py's
  // _attach_extras) — there is no separate GET for the plural /variants
  // sub-route, only POST (create), so the entity fetch is the single
  // source for a detail page's variant list.
  getEntity: (entityType, id) => request("GET", `/api/${entityType}s/${id}`),
  entityDeltas: (entityType, id) => request("GET", `/api/${entityType}s/${id}/deltas`),
  updateEntity: (type, id, fields) => request("PUT", `/api/${type}s/${id}`, fields),
  deleteEntity: (type, id) => request("DELETE", `/api/${type}s/${id}`),
  setScreenParent: (id, parentId) => request("PUT", `/api/screens/${id}/parent`, { parent_id: parentId }),
  // Flow graph writes; each returns the flow as getEntity does (wiring checked).
  addFlowStep: (id, body) => request("POST", `/api/flows/${id}/steps`, body),
  moveFlowStep: (id, stepId, position) => request("PUT", `/api/flows/${id}/steps/${stepId}`, { position }),
  removeFlowStep: (id, stepId) => request("DELETE", `/api/flows/${id}/steps/${stepId}`),
  addFlowEdge: (id, body) => request("POST", `/api/flows/${id}/edges`, body),
  setFlowEdgeLabel: (id, edgeId, label) => request("PUT", `/api/flows/${id}/edges/${edgeId}`, { label }),
  removeFlowEdge: (id, edgeId) => request("DELETE", `/api/flows/${id}/edges/${edgeId}`),
  linkScreen: (type, id, screenId) => request("POST", `/api/${type}s/${id}/link-screen`, { screen_id: screenId }),
  unlinkScreen: (type, id, screenId) => request("DELETE", `/api/${type}s/${id}/link-screen`, { screen_id: screenId }),
  selectVariant: (variantId) => request("PUT", `/api/variants/${variantId}/select`),
  updateVariant: (variantId, fields) => request("PATCH", `/api/variants/${variantId}`, fields),
  deleteVariant: (variantId) => request("DELETE", `/api/variants/${variantId}`),

  // positions: [{variant_id, x, y}], lane-relative world px; replaces the entity's set.
  savePositions: (entityType, id, positions) => request("PUT", `/api/${entityType}s/${id}/positions`, { positions }),
  clearPositions: (entityType, id) => request("DELETE", `/api/${entityType}s/${id}/positions`),

  listElements: () => request("GET", "/api/elements"),
  getElement: (id) => request("GET", `/api/elements/${id}`),
  patchElementParams: (id, params) => request("PATCH", `/api/elements/${id}/params`, params),
  approveElement: (id, body) => request("POST", `/api/elements/${id}/approve`, body || {}),
  forkElement: (id, body) => request("POST", `/api/elements/${id}/fork`, body),
  elementUsage: (id) => request("GET", `/api/elements/${id}/usage`),
  elementHistory: (id) => request("GET", `/api/elements/${id}/history`),
  createElement: (role, variant) => request("POST", "/api/elements", { role, variant }),
  deleteElement: (id) => request("DELETE", `/api/elements/${id}`),
  unsetElementParam: (id, name) => request("DELETE", `/api/elements/${id}/params/${encodeURIComponent(name)}`),
  // Preferred values at every scope: [{scope, scope_key, param, value, approve_count}].
  listPrefs: () => request("GET", "/api/elements/prefs"),
  // Undo an approval. key: the element key (element scope), a role or an element key (role scope); unused for global.
  deletePref: (scope, key, param) => request("DELETE", "/api/elements/prefs", { scope, key, param }),

};

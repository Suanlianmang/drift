// api.js — thin fetch wrappers over /api/*.

async function request(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `${method} ${path} failed (${res.status})`);
  return data;
}

export const api = {
  listScreens: () => request("GET", "/api/screens"),
  listComponents: () => request("GET", "/api/components"),
  listFlows: () => request("GET", "/api/flows"),

  listElements: () => request("GET", "/api/elements"),
  getElement: (id) => request("GET", `/api/elements/${id}`),
  patchElementParams: (id, params) => request("PATCH", `/api/elements/${id}/params`, params),
  approveElement: (id, body) => request("POST", `/api/elements/${id}/approve`, body || {}),
  forkElement: (id, body) => request("POST", `/api/elements/${id}/fork`, body),
  elementUsage: (id) => request("GET", `/api/elements/${id}/usage`),

  colorCombos: (limit) => request("GET", `/api/colors/combos${limit ? `?limit=${limit}` : ""}`),
};

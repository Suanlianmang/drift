// sse.js — live events. The server sends 'design:[paths]' (design files
// changed), 'reload' (an API mutation: data changed) and 'elements' (a param
// write). parseSseMessage classifies them; connectSSE hands each to the
// caller's dispatch. 'elements' busts elements.css first so the ripple lands
// without losing scroll position.

export function parseSseMessage(data) {
  if (data === "reload") return { kind: "data" };
  if (data === "elements") return { kind: "elements" };
  if (typeof data === "string" && data.startsWith("design:")) {
    try {
      const files = JSON.parse(data.slice("design:".length));
      if (Array.isArray(files) && files.every((f) => typeof f === "string")) return { kind: "design", files };
    } catch (_err) {
      return null;
    }
  }
  return null;
}

export function connectSSE(dispatch) {
  const source = new EventSource("/sse/reload");

  source.onmessage = (event) => {
    const msg = parseSseMessage(event.data);
    if (!msg) return;
    if (msg.kind === "elements") bustElementsCss();
    dispatch(msg);
  };

  source.onerror = () => {
    // Browser auto-reconnects; nothing to do.
  };

  return source;
}

function bustElementsCss() {
  document.querySelectorAll('link[href^="/drift/elements.css"]').forEach((link) => {
    link.href = `/drift/elements.css?t=${Date.now()}`;
  });
  document.querySelectorAll("iframe").forEach((iframe) => {
    try {
      iframe.contentDocument
        .querySelectorAll('link[href^="/drift/elements.css"]')
        .forEach((link) => { link.href = `/drift/elements.css?t=${Date.now()}`; });
    } catch (_err) {
      // Cross-origin iframe (shouldn't happen — same origin) — ignore.
    }
  });
}

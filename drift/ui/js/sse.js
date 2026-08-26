// sse.js — live reload. 'reload' (design file changed) reloads the page;
// 'elements' (a param write) swaps the elements.css href with a
// cache-buster instead, so the ripple lands without losing scroll position.

export function connectSSE(onElementsChanged) {
  const source = new EventSource("/sse/reload");

  source.onmessage = (event) => {
    const message = event.data;
    if (message === "elements") {
      bustElementsCss();
      if (onElementsChanged) onElementsChanged();
    } else if (message === "reload") {
      location.reload();
    }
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

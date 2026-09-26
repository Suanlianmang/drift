// views/elements.js — element identity list + detail page.
//
// Detail page: current params are editable; typing updates every usage
// iframe's custom property live via contentDocument (zero network cost),
// and only committing (blur / Enter) sends one PATCH to the server.

import { h, previewIframe } from "/ui/js/dom.js";

function elementRow(el, onOpen) {
  const paramStr = Object.entries(el.params).map(([k, v]) => `${k}=${v}`).join("  ") || "(no params)";
  return h("div", { class: "card", onclick: () => onOpen(el.key) }, [
    h("div", { class: "card-body" }, [
      h("div", { class: "card-title" }, el.key),
      h("div", { class: "card-meta" }, [
        h("span", { class: `badge status-${el.status}` }, el.status),
        h("span", {}, `  ${paramStr}`),
      ]),
    ]),
  ]);
}

export async function elementsListView(container, { api, navigate }) {
  const items = await api.listElements();
  container.appendChild(
    h("div", {}, [
      h("div", { class: "section-title" }, `Elements (${items.length})`),
      items.length
        ? h("div", { class: "grid" }, items.map((el) => elementRow(el, (key) => navigate("element", { key }))))
        : h("div", { class: "empty-state" }, "No element identities scanned yet. Add data-drift=\"role/variant\" to your markup."),
    ])
  );
}

// Every usage iframe (attribute selector, not JS template literal, so
// element keys/filenames with quotes can't break out).
function usageIframes(host) {
  return Array.from(document.querySelectorAll("iframe[data-usage-key]")).filter(
    (iframe) => iframe.dataset.usageKey === host.file
  );
}

function elementSwatch(element) {
  const swatch = h("div", { class: "element-swatch" }, element.key);
  for (const [name, value] of Object.entries(element.params)) {
    swatch.style.setProperty(`--${name}`, value);
  }
  return swatch;
}

function livePreviewSet(key, usage, swatchEl, name, value) {
  swatchEl.style.setProperty(`--${name}`, value);
  // The generated stylesheet scopes params as [data-drift="key"] { --name: value; }.
  // A property set directly on the matching element beats one inherited from
  // <html>, so the preview must target that element, not documentElement —
  // and only that element, not every data-drift identity on the page.
  for (const host of usage) {
    for (const iframe of usageIframes(host)) {
      if (!iframe.contentDocument) continue;
      try {
        const targets = iframe.contentDocument.querySelectorAll(`[data-drift="${key}"]`);
        for (const target of targets) target.style.setProperty(`--${name}`, value);
      } catch (_err) {
        // Cross-origin — shouldn't happen (same origin), ignore defensively.
      }
    }
  }
}

function paramRow(key, name, current, diffRow, usage, swatchEl, onCommit) {
  const drifted = diffRow && diffRow.drifted;
  return h("div", { class: `param-row${drifted ? " drift" : ""}` }, [
    h("span", { class: "name" }, name),
    h("input", {
      value: current,
      oninput: (e) => livePreviewSet(key, usage, swatchEl, name, e.target.value),
      onchange: (e) => onCommit(name, e.target.value),
    }),
    h("span", { class: "preferred" },
      diffRow && diffRow.preferred ? `preferred: ${diffRow.preferred} (${diffRow.scope})` : "no preference set"),
  ]);
}

export async function elementDetailView(container, { api, params, rerender }) {
  const key = params.key;
  const items = await api.listElements();
  const element = items.find((e) => e.key === key);
  if (!element) {
    container.appendChild(h("div", { class: "empty-state" }, `Element "${key}" not found.`));
    return;
  }

  const [detail, usage] = await Promise.all([api.getElement(element.id), api.elementUsage(element.id)]);
  const diffByParam = Object.fromEntries((detail.diff || []).map((row) => [row.param, row]));

  // The server broadcasts an "elements" SSE event on every successful
  // PATCH/approve to /api/elements/* (server/app.py's _delegate), which
  // main.js turns into a full router.render(). Calling rerender() here too
  // would tear down and reload every usage iframe twice per commit — the
  // SSE path is the only re-render trigger; this function only needs to
  // handle the failure case (the live preview never had a chance to leave
  // a stale, unsaved value on screen).
  async function commit(name, value) {
    try {
      await api.patchElementParams(element.id, { [name]: value });
    } catch (err) {
      livePreviewSet(element.key, usage, swatch, name, element.params[name] || "");
      alert(`Failed to save ${name}: ${err.message}`);
      await rerender();
    }
  }

  async function approveAll() {
    try {
      await api.approveElement(element.id, { scope: "element" });
    } catch (err) {
      alert(`Failed to approve: ${err.message}`);
      await rerender();
    }
  }

  const paramNames = Array.from(new Set([...Object.keys(element.params), ...Object.keys(diffByParam)]));
  const swatch = elementSwatch(element);

  container.appendChild(
    h("div", {}, [
      h("div", { class: "section-title" }, element.key),
      h("div", { class: "element-detail" }, [
        h("div", { class: "element-params" }, [
          swatch,
          ...paramNames.map((name) =>
            paramRow(element.key, name, element.params[name] || "", diffByParam[name], usage, swatch, commit)
          ),
          h("button", { class: "btn primary", onclick: approveAll, style: { marginTop: "16px" } }, "Approve current values"),
        ]),
        h("div", {}, [
          h("div", { class: "section-title" }, `Used in (${usage.length})`),
          usage.length
            ? h("div", { class: "usage-grid" }, usage.map((u) =>
                h("div", { class: "card" }, [
                  h("div", { class: "card-preview" }, [
                    previewIframe({ src: `/design/${u.file}`, "data-usage-key": u.file }),
                  ]),
                  h("div", { class: "card-body" }, [h("div", { class: "card-meta" }, `${u.host_type} #${u.host_id}  ${u.file}`)]),
                ])
              ))
            : h("div", { class: "empty-state" }, "Not referenced anywhere yet."),
        ]),
      ]),
    ])
  );
}

// views/elements.js — element identity list + detail page.
//
// Detail page: current params are editable; typing updates every usage
// iframe's custom property live via contentDocument (zero network cost),
// and only committing (blur / Enter) sends one PATCH to the server.

import { h } from "/ui/js/dom.js";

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

function livePreviewSet(usage, name, value) {
  for (const host of usage) {
    const iframe = document.querySelector(`iframe[data-usage-key="${host.file}"]`);
    if (!iframe || !iframe.contentDocument) continue;
    try {
      iframe.contentDocument.documentElement.style.setProperty(`--${name}`, value);
    } catch (_err) {
      // Cross-origin — shouldn't happen (same origin), ignore defensively.
    }
  }
}

function paramRow(name, current, diffRow, usage, onCommit) {
  const drifted = diffRow && diffRow.drifted;
  return h("div", { class: `param-row${drifted ? " drift" : ""}` }, [
    h("span", { class: "name" }, name),
    h("input", {
      value: current,
      oninput: (e) => livePreviewSet(usage, name, e.target.value),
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

  async function commit(name, value) {
    await api.patchElementParams(element.id, { [name]: value });
    await rerender();
  }

  async function approveAll() {
    await api.approveElement(element.id, { scope: "element" });
    await rerender();
  }

  const paramNames = Array.from(new Set([...Object.keys(element.params), ...Object.keys(diffByParam)]));

  container.appendChild(
    h("div", {}, [
      h("div", { class: "section-title" }, element.key),
      h("div", { class: "element-detail" }, [
        h("div", {}, [
          ...paramNames.map((name) =>
            paramRow(name, element.params[name] || "", diffByParam[name], usage, commit)
          ),
          h("button", { class: "btn primary", onclick: approveAll, style: { marginTop: "16px" } }, "Approve current values"),
        ]),
        h("div", {}, [
          h("div", { class: "section-title" }, `Used in (${usage.length})`),
          usage.length
            ? h("div", { class: "usage-grid" }, usage.map((u) =>
                h("div", { class: "card" }, [
                  h("div", { class: "card-preview" }, [
                    h("iframe", { src: `/design/${u.file}`, "data-usage-key": u.file, tabIndex: -1 }),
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

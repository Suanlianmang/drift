# Drift — Rebuild Backlog

Ordered by dependency. `[ ]` not started · `[~]` in progress · `[x]` done.
Architecture decisions referenced as **(D#)** are defined in the architecture plan for this rebuild.

---

## P0 — Rename + package skeleton (blocks everything)

- [x] Restructure flat `*.py` into a `drift/` package: `paths.py`, `db/`, `cli/`, `capture/`, `analysis/`, `server/`, `data/`, `ui/`. **(D11)**
- [x] `paths.py` owns every path constant + `configure(cwd)`. Nothing else builds paths. Project dir `.folio/` → `.drift/`, install dir `~/.folio` → `~/.drift`, env `FOLIO_PORT` → `DRIFT_PORT`.
- [x] Rename binary/wrapper `folio` → `drift` in `install.sh`; make the `ui/` copy recursive (it currently copies `ui/*.html|css|js` flat and will drop `ui/css/`, `ui/js/`).
- [x] Rename include directive `rel="folio-component"` → `rel="drift-component"`.
- [x] Update `README.md`, `CLAUDE.md`, `system.md` template, `get.sh`, `skill-install.sh`. Do not touch `~/.folio` or `~/.claude`.
- [x] `cli/__init__.py` exposes `main(argv, out)` — no bare `sys.argv` / `print` inside command functions. **(seam)**
- [x] Global `--json` flag: every command returns a result object; `cli/render.py` formats human or JSON. **(D7)**

## P1 — DB layer + new schema

- [x] Move DDL to `drift/data/schema.sql`, applied wholesale at `init`. Delete all `_migrate_*` functions — fresh schema, no migration path.
- [x] New tables: `elements`, `element_params`, `element_param_history`, `param_prefs`, `element_usage`, `file_signatures`, `suggestions`, `rules`, `checklist_items`, `impl_links`, `settings`, `color_refs`, `color_combos`, `color_combo_members`.
- [x] Add `origin` to `component_usage`; add `variant_id`, `file` so scanner-derived and manual links coexist.
- [x] Indexes: `elements(key)`, `element_usage(element_id)`, `element_usage(host_type,host_id)`, `deltas(entity_type,entity_id)`, `param_prefs(scope,scope_key)`.
- [x] `db/` split by domain: `entities.py`, `variants.py`, `elements.py`, `prefs.py`, `deltas.py`, `colors.py`, `quality.py`. Connection + schema in `db/__init__.py`.
- [x] `clock.py` (`now()`) and `ids.py` (filename suffixes) — the only sources of time/randomness. **(seam)**

## P2 — Scanner (populates usage; needs P1)

- [x] `analysis/scan.py` — `html.parser.HTMLParser` subclass extracting `data-drift="role/variant"` occurrences, `rel="drift-component"` includes, inline `style` overrides, structural signature, 5-gram shingles. Pure function `scan_html(text) -> ScanResult`; caller does file I/O. **(seam)**
- [x] Auto-create unknown element identities on scan with `origin='scanned'`, `status='exploring'`, no params.
- [~] `element_usage` + `component_usage` + `file_signatures` are derived caches — rebuilt per file wholesale, never hand-edited. (`element_usage` is fully cleared+rebuilt per file; `component_usage` scanned rows are insert-or-ignore without clearing stale rows first — a removed `drift-component` include can leave a stale scanned link. Orchestration lives in `cli/cmd_quality.py:run_scan`, not in `analysis/` — kept `analysis/scan.py` pure per the seam.)
- [x] Incremental: skip files whose `(mtime, size)` matches `file_signatures`.
- [x] `drift scan [--force]`; run implicitly after `add-variant` and on server start.

## P3 — CLI quick fixes (independent, high value, land early)

- [x] `log` returns the delta ID (fixes dead `record-outcome --delta-id`). Covered generally by `--json`, but human output must print `delta #N` too.
- [x] `screenshot --variant-id N` — capture any variant directly, no select/screenshot/reselect dance.
- [x] `add-variant --from-variant-id N` — copy the source file to a new filename in `.drift/design/`, carry over `ui_description`/`rationale`, attach to the same parent.
- [x] `select-variant` copies the variant's rationale to the parent screen when the parent's rationale is empty; never overwrite a non-empty one; `--rationale` overrides.

## P4 — Capture rework (needs P1; measure endpoint from P6 or a minimal early stub)

- [x] `capture/chrome.py` — single `run_chrome(url, out, width, height, extra) -> CompletedProcess` seam. Nothing else spawns a process for Chrome. **(seam)** (Deviation: `serve`/`update` CLI commands still use `subprocess.run` directly for unrelated purposes — daemonizing the server process and running `curl`/`git clone` — not for Chrome. `capture/chrome.py` is the only Chrome spawn.)
- [x] Layout-pinning prelude injected identically in measure and capture passes, so bbox stays valid when the viewport changes. **(D5)**
- [x] `screenshot --element "<selector>"` — pass 1 measures bbox and POSTs it to `/api/measure/<token>`; pass 2 pins layout width, translates the page, sizes the window to the crop. Verified end-to-end against a running server (70x43px crop of a button). `--height` was kept (documented as ignored when `--element` is set) rather than deleted outright, to avoid breaking the plain full-page capture path.
- [x] `compare --variant-ids 24,27,28` — server renders `/compare?ids=…` as an HTML contact sheet of live iframes; one Chrome capture produces the stitched PNG via `drift compare --variant-ids ...`. No PNG stitching library. **(D4)**

## P5 — Element identity CLI (needs P1 + P2)

- [x] `drift elements list|show|add|fork|delete`
- [x] `drift elements set --key button/primary --param radius --value 8px` — writes `element_params` + history(`source='set'`). Does **not** touch prefs.
- [x] `drift elements approve --key button/primary [--param radius] [--scope element|role|global]` — promotes current values into `param_prefs`, bumps `approve_count`. **(D6)**
- [x] `drift elements fork --from button/primary --variant danger --reason "…"` — new identity seeded from source params + resolved prefs, `parent_id` set. Divergence forks; it never overwrites a shared default.
- [x] Pref resolution order: element → role → global. Surfaced in `show` as preferred-vs-current, flagging drift.
- [x] `drift elements usage --key button/primary` — which screens/components/files reference it.

## P6 — Server API + live propagation (needs P5)

- [x] Split `server.py`: `server/app.py` (router), `api.py`, `static.py`, `inline.py`, `sse.py`. `api.handle(method, path, query, body) -> (status, headers, body)` is pure — testable without sockets. **(seam)**
- [x] `GET /drift/elements.css` — generated stylesheet, one `[data-drift="key"]` block per identity emitting its params as custom properties. Cached in memory, invalidated on write.
- [x] Auto-inject the `elements.css` link into every served design HTML at the same point component includes are resolved. Authors never link it manually.
- [x] Element endpoints: `GET/POST /api/elements`, `GET/DELETE /api/elements/<id>`, `PATCH /api/elements/<id>/params`, `POST /api/elements/<id>/approve`, `POST /api/elements/<id>/fork`, `GET /api/elements/<id>/usage`.
- [x] `POST /api/measure/<token>` + `GET /api/measure/<token>` — bbox handoff for P4.
- [x] SSE gains an `elements` event. Client swaps the `elements.css` href with a cache-buster instead of reloading the page — the ripple lands without losing scroll position. **(D10)**
- [x] Fix `_RE_UI` to allow subdirectories (`^/ui/([\w./\-]+)$`) with a path-traversal guard.

## P7 — UI rebuild (needs P6 for the element page)

- [x] Delete `ui/dashboard.{html,css,js}`. Rebuild from scratch, not patched.
- [x] Structure: `ui/index.html`, `ui/css/{reset,tokens,layout,components}.css`, `ui/js/{main,router,api,store,sse,dom}.js`, `ui/js/views/*.js`. Native ES modules, no build step, no framework. `dom.js` is a ~60-line `h()` helper.
- [x] Nav order **Elements → Components → Screens → Flows** — systems before screens.
- [~] Element page: current params editable, resolved preferred defaults shown alongside, live grid of iframes of every screen using that identity. Live preview implemented via input `oninput` -> `contentDocument.style.setProperty` on each usage iframe (zero network); commit (`onchange`) sends one `PATCH`. (Not literal drag — a text input serves the same "live preview, explicit commit" contract for v1.) **(D10)**
- [x] Compare: dedicated `#/compare` route, click-to-add selection up to 4, persistent compare bar at ≥2. Not a modal. Same page the CLI screenshots. **(D4)**
- [x] No data tables — previews and whitespace, symmetrical layout, system font, 2 weights, ≤4 visible actions with secondary/destructive in overflow.

## P8 — Analysis + quality gates (needs P2 signatures)

- [x] `analysis/similarity.py` — shingle Jaccard + `difflib` over cached signatures; O(n²) over cached sets, no re-parsing.
- [x] `drift audit` — cross-file near-duplicate markup → `extract-component` suggestions. Suggest-only, never auto-refactor.
- [x] `suggestions` table with `fingerprint` dedupe; `drift suggestions list|dismiss`. Dismissed never resurfaces.
- [x] `analysis/lint.py` + `drift lint` — checks: `no-raw-hex`, `element-declared`, `banned-phrase`, `param-hardcoded` (inline override of a managed param → suggest a fork), `weights` (>2 font weights). (`token-only` check exists in `lint.py` but is not wired into `run_all` by default — raw-px literals are noisy without a token catalog to compare against; callers can opt in explicitly.)
- [x] `analysis/contrast.py` + `drift check contrast` — WCAG ratio over params named `fg`/`bg` (or `text`/`surface`), `--pair a:b` override. Convention-driven, no pairs table. **(D3)**
- [x] Rule promotion: group deltas by normalized `(target, to_val)`; ≥3 occurrences across ≥2 entities → `promote-rule` suggestion (wired into `drift audit`). `drift rules promote --suggestion-id N` inserts into `rules`; `sync-system` regenerates the system.md rules block. Detect automatically, accept explicitly — never silent. **(D2)**
- [~] `drift link-impl --id N --path <shipped-file>` + `drift check impl` — hash divergence on both sides, plus a `data-drift` key diff between mock and shipped file. (Implemented as a top-level command rather than `drift screens link-impl` — simpler argparse surface, same behavior.)

## P9 — Color reference (independent after P1)

- [~] Vendored `drift/data/colors.json` as a curated fallback set (20 named combos, same shape as Sanzo Wada), not the original dataset — offline sourcing wasn't possible in this environment. Loaded into `color_refs` / `color_combos` at `init` so it is joinable in SQL. No runtime fetch, no new code dependency. **(D8)**
- [x] sRGB → Lab + CIE76 ΔE for nearest-color lookup (~30 lines, stdlib math, in `cli/cmd_colors.py`).
- [x] `drift colors combos [--near <hex>] [--limit N]`, `drift colors near <hex>`, `drift colors show <combo-id>`; `GET /api/colors/combos`.
- [ ] `drift context` surfacing relevant color combos; `lint` flagging colors far from any reference entry. Not implemented — `drift context`'s PREFERRED DEFAULTS/EXISTING ELEMENTS sections cover param reuse but don't cross-reference `color_refs` yet.

## P10 — Context + checklist gate

- [x] `drift context` (no `--type`/`--id`) gains sections in this order: PREFERRED DEFAULTS · EXISTING ELEMENTS · EXISTING COMPONENTS · OPEN SUGGESTIONS · RULES · RECENT OUTCOMES. Reuse-before-reinvent without Claude having to ask. (The original per-entity `--type screen --id N` context mode is preserved as-is for the pre-flight iteration loop — `drift context` is now dual-mode rather than a breaking rename.)
- [x] `drift context --new-screen "<description>"` — ranks reuse candidates by token overlap against component names/descriptions (`difflib`, stdlib).
- [x] `checklist_items` seeded lazily per entity from `settings` (`empty`, `overflow`, `error`, `loading`); `drift checklist show|set`.
- [x] `set-status --status finalised` blocked unless every item is `done` or `na`; `--force` escapes and prints what was skipped.

---

## Carried forward — already done, keep working through the rewrite

- [x] `add-variant --file /absolute/path` copies into the design dir, stores filename only
- [x] `init` seeds from the project design dir, warns about a top-level `design/`
- [x] `select-variant --id` / `--file` alternatives on all three entity types
- [x] `log --variant-id N` attaches logs to a specific variant
- [x] Rationale rendered on dashboard cards *(re-implemented in the P7 rebuild — card-meta on entity cards)*
- [x] Screen components shown on screen cards *(component links carried through `entities_db`; not yet surfaced on the P7 screen card UI specifically — data is available via `GET /api/screens`)*
- [x] Server-side component include, recursive, depth limit 10 *(renamed to `drift-component` in P0)*

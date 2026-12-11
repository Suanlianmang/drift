# drift

A terminal tool for tracking design exploration alongside AI coding sessions. Keeps screens, components, and flows — each with multiple variants — moving through an explicit lifecycle: **exploring → approved → finalised**. Produces a `system.md` that gives Claude a ground-truth record of what was decided and why.

drift also tracks **element identities** — shared visual properties (`data-drift="role/variant"`) that live once and ripple to every screen that uses them, instead of being copy-pasted into N files.

(Formerly named "folio" — full rename, no migration path from old `.folio/` project data.)

## Install

Requires Python 3.11+. No external dependencies (stdlib only).

```sh
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash
```

Restart your shell (or source your rc file) after install. Re-running the same command updates an existing install.

## Setup

Run once per project, from the project root:

```sh
drift init
```

Creates `.drift/` with the SQLite database, screenshots directory, and `system.md`. If `.drift/design/` contains HTML files, they are automatically seeded as screens. drift warns if a top-level `design/` directory exists to prevent path confusion.

Add `.drift/` to your `.gitignore` — it contains local state, not source.

## Concepts

**Screens, components, and flows** are the three tracked entity types. Each holds multiple **variants** — HTML files representing different design attempts. One variant can be marked as selected (the current working version).

**Status** moves in one direction: `exploring` → `approved` → `finalised`. Finalising is gated by a per-entity checklist (empty / overflow / error / loading states) unless `--force` is passed.

**Element identities** are the propagation mechanism. Mark an element `data-drift="role/variant"` in markup; the server generates `/drift/elements.css` with one rule block per identity and auto-injects it into every served design file. Change a param once, every screen using that identity updates. A per-instance inline-style override still works (it wins on CSS specificity) but `drift lint` flags it as a divergence and suggests forking a new identity instead of silently drifting.

**`system.md`** is a markdown file inside `.drift/` that Claude reads as context. Run `sync-system` after any approval to update it with the decisions table.

## Full command reference and workflow

See [`drift.md`](drift.md) — the `/drift` skill file — for the complete command reference, the mandatory pre-flight/post-flight iteration loop, and the element-identity workflow.

## Project structure

```
.drift/
  design.db        # SQLite database (screens/components/flows, variants, elements, deltas, ...)
  design/          # HTML design files (place variant files here)
  screenshots/     # captured PNGs from `drift screenshot`
  system.md        # decisions table + global rules, read by Claude as context
```

Tool installed globally at `~/.drift/` — the `drift` wrapper runs `python3 -m drift.cli` against `~/.drift/lib/drift`.

## Codebase layout

```
drift/
  paths.py         cwd-relative path constants + configure(cwd) — the only path source
  clock.py         now() — the only time source
  ids.py           filename suffixes — the only randomness source
  data/            schema.sql, system.md template, colors.json
  db/              connection + schema init, split by domain: entities, variants, elements,
                   prefs, deltas, colors, quality. SQL lives here, nowhere else.
  analysis/        scan, lint, similarity, contrast, normalize, promote — pure str -> result
                   functions, no file I/O, testable with string literals
  capture/         chrome.py (the only subprocess spawn for headless Chrome), bbox.py, sheet.py
  server/          app.py (router/socket glue), api.py (pure handle(method,path,query,body)),
                   static.py, inline.py, sse.py
  cli/             __init__.py (main(argv, out)), cmd_*.py per command group, render.py
                   (owns all terminal output)
  ui/              index.html, css/, js/ — native ES modules, hash router, no build step
```

## Quality gates

```sh
drift scan                 # discover data-drift identities + drift-component includes
drift lint                 # raw hex, hardcoded params that should be a fork, font-weight sprawl, ...
drift audit                 # near-duplicate markup across files -> extract-component suggestions
drift check contrast        # WCAG contrast over fg/bg-style element params
drift check impl            # compare a shipped implementation file against its mock
```

Suggestions are surfaced, never auto-applied: `drift suggestions list`, `drift suggestions dismiss --id N`, `drift rules promote --suggestion-id N`.

## Internals

Mechanics moved out of the `/drift` skill file (`drift.md`) to keep it short.

**Dashboard capture.** `drift screenshot --route` loads `/?capture=1#/<route>`: the `capture` flag turns off the dashboard's SSE live-reload connection. Headless Chrome's `--virtual-time-budget` pauses while any fetch is pending, and SSE never finishes, so without the flag Chrome writes no file and is killed at the timeout. Plain `--screenshot` without the budget fires at the load event, before the view's API fetch lands, so you get an empty page. Design-file captures don't open SSE and aren't affected.

**The server is per project.** Each project runs its own server (`.drift/server.pid` holds an flock, `.drift/server.json` the port); a second `drift serve` in the same project reports the running one, and different projects run side by side, each auto-picking a free port from 7842 up. `drift serve --status` prints the URL for the current project. `--route`, `--element`/`--js`/`--class` and `drift compare` need that server running and fail with a plain error otherwise; plain `drift screenshot` is more lenient: with no server it is treated the same as no server at all and falls back to the `file://` capture path (with the usual "drift params unresolved" warning).

**Lint selector mapping.** Lint matches the rule's selector against the file's markup, including markup strings in `<script>`. Supported selectors: tag, `*`, `.class`, `#id`, `[attr]`/`[attr=v]`, compounds, descendant/`>`, `:root`. Other pseudos are ignored; `:not/:has/:is/:where`, `+`/`~` and nesting are not mapped. Classes that only JS adds (`.done`, `.open`) are ignored when matching. Elements created with `createElement` + `className` can't be mapped.

**Script scan.** data-drift inside `<script>` is scanned: markup strings (`innerHTML`, template literals), `setAttribute('data-drift', 'role/variant')`, `el.dataset.drift = 'role/variant'`. Interpolated keys (`${...}`) are ignored, and a `data-drift="..."` written inside a `//` line comment is scanned as if live.

**Dashboard.** Elements page: params are editable inline, resolved preferred defaults sit alongside, and a live grid shows every screen using that identity. Typing updates the preview iframes instantly (no network round-trip); committing sends one `PATCH`. Live reload runs over SSE: design file edits reload the page; an element param write swaps just the `elements.css` link (no full reload, scroll position kept).

## Development

Contributors use [uv](https://docs.astral.sh/uv/). Users install with the command in Install above.

```sh
uv sync                                                  # create .venv from pyproject.toml
uv run python -m unittest discover -s tests -t .         # full test suite
uv run --project <repo> drift serve                      # dev server, run from a scratch project dir
```

Run the dev server from a scratch project (`uv run --project <repo> drift init` once), not a real project. Servers are per project and pick a free port, so no `HOME` override is needed; `drift serve --status` prints the URL. Do not run `install.sh` against your real `~/.drift` while developing.

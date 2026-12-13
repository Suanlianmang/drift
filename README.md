# drift

A terminal tool for tracking design exploration alongside AI coding sessions. Keeps screens and components (each with multiple variants) and the flows between screens moving through an explicit lifecycle: **exploring → approved → finalised**. Claude reads what was decided and why (status, rationale, logged outcomes) through `drift tree` and `drift context`; `system.md` holds the project's global rules.

drift also tracks **element identities** — shared visual properties (`data-drift="role/variant"`) that live once and ripple to every screen that uses them, instead of being copy-pasted into N files.

(Formerly named "folio" — full rename, no migration path from old `.folio/` project data.)

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). The installer creates a venv at `~/.drift/venv` with drift's dependencies and downloads Playwright's Chromium (used for screenshots and lint).

```sh
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash
```

One command installs the CLI and, when Claude Code's config directory (`${CLAUDE_CONFIG_DIR:-~/.claude}`) exists, the matching `/drift` skill. Restart your shell (or source your rc file) afterwards. To update, run `drift update` (or re-run the same command): it reinstalls the CLI and the skill that matches it. Check the installed version with `drift --version`.

## Using drift with Claude Code

drift ships a Claude Code skill, `/drift`, that tells Claude how to work in a drift project. The installer puts it in `${CLAUDE_CONFIG_DIR:-~/.claude}/skills/drift/`. To install or reinstall only the skill:

```sh
drift skill install [--dest PATH] [--force]
```

Start a new Claude Code session after installing; running sessions do not pick it up. Type `/drift` to start a design session. Claude can also load the skill on its own when you work in a project with a `.drift/` directory, but that is matched on the skill's description, so `/drift` is the sure way.

A session looks like this:

- Claude checks that drift is set up and asks before installing anything.
- It orients with `drift tree` and `drift context`, then reports what exists and what needs a decision.
- Each iteration: read `drift context`, state the constraints and the test, write the HTML, `drift log` the change, `drift screenshot` and read the image back, then fix whatever lint or inspect flags.
- Your board verdicts (Keep / Revise / Drop) and notes reach Claude through `drift context`, so you do not need to repeat them in chat.

The skill is copied from the installed CLI, so it always matches the CLI version. Notes:

- With a custom `CLAUDE_CONFIG_DIR`, run the installer or `drift update` with it set (for example from inside Claude Code). Otherwise the skill lands in `~/.claude`.
- An old `commands/drift.md` that drift wrote is removed on install. A `commands/drift.md` drift did not write is kept, with a warning; remove it if `/drift` loads the old instructions.
- `drift skill install` refuses to replace a `skills/drift` folder that drift did not write. `--force` replaces it.

## Setup

Run once per project, from the project root:

```sh
drift init
```

Creates `.drift/` with the SQLite database, screenshots directory, and `system.md`. If `.drift/design/` contains HTML files, they are automatically seeded as screens. drift warns if a top-level `design/` directory exists to prevent path confusion.

Add `.drift/` to your `.gitignore` — it contains local state, not source.

## Concepts

**Screens, components, and flows** are the three tracked entity types. Screens and components hold multiple **variants** — HTML files representing different design attempts. One variant can be marked as selected (the current working version). A **flow** is screens placed as steps; its arrows are the `/screen/<id>` links in the steps' files, and the dashboard can play a flow through the real pages.

**Status** is `exploring`, `approved` or `finalised`, and can be set to any of them. Approving or finalising needs a rationale (`--rationale`) first, and finalising is refused while an approval condition is open. A finalised item is locked (no new variants, selections, edits, logs or flow edits) until its status is set back to `approved` or `exploring`.

**Usage context and approval conditions.** A screen can carry a usage context (`drift screens set --id N --context "one-handed, outdoors"`): how and where it is used, shown in `drift context`, `drift tree` and the board's Info sheet. Approving can carry conditions: `drift screens set --id N --status approved --condition "desktop only"` (repeatable) records what the approval does not cover. Conditions stay open until closed with `drift screens resolve-condition --condition-id N` (or `--waive`, `--note`), and any open condition blocks finalising.

**Trying a component variant in a screen.** `?use=FILE` on `/design/<host>.html` or `/screen/<id>` renders the screen with another variant of an included component swapped in, at every include depth. Nothing is written. `drift screenshot` and `drift inspect` take `--use FILE` (repeatable, needs the server), and the component variant sheet on the board lists a "Try in" link per screen that uses it, opening the screen's variant file that includes the component (the chosen one when it does).

**Notes** are short review or handoff comments on a screen, component or flow (optionally tagged to one variant). The user writes them in the board's Info sheet, Claude with `drift note add` / `drift note resolve`; handoff notes are free-form notes for whoever builds the design, separate from approval conditions. `drift context` lists open notes and handoff notes, and reports new or resolved ones since the last read.

**Element identities** are the propagation mechanism. Mark an element `data-drift="role/variant"` in markup; the server generates `/drift/elements.css` with one rule block per identity and auto-injects it into every served design file. Change a param once, every screen using that identity updates. A per-instance inline-style override still works (it wins on CSS specificity) but `drift lint` flags it as a divergence and suggests forking a new identity instead of silently drifting.

**`system.md`** is a markdown file inside `.drift/` that Claude reads as context. It holds the project's global rules.

## Full command reference and workflow

See the drift skill (`drift/skill/SKILL.md` and `drift/skill/references/`) for the mandatory iteration loop, the complete command reference and the element-identity workflow.

Scan, inspect and lint:

```sh
drift scan                 # discover data-drift identities + drift-component includes
drift inspect --type screen --id 1   # measure the rendered page: overflow, clipping, overlap, tap targets, contrast, console/request errors
drift lint                 # raw hex, hardcoded params that should be a fork, font-weight sprawl, ...
```

## Project structure

```
.drift/
  design.db        # SQLite database (screens/components/flows, variants, elements, deltas, ...)
  design/          # HTML design files (place variant files here)
  screenshots/     # captured PNGs from `drift screenshot`
  system.md        # global rules, read by Claude as context
```

Tool installed globally at `~/.drift/`: a uv venv (`~/.drift/venv`) holding drift and its dependencies, and a `~/.drift/bin/drift` wrapper. Needs [uv](https://docs.astral.sh/uv/).

## Codebase layout

```
drift/
  paths.py         cwd-relative path constants + configure(cwd) — the only path source
  clock.py         now() — the only time source
  ids.py           filename suffixes — the only randomness source
  flows.py         a flow's arrows, derived from the /screen/<id> links in its step files
  swap.py          validates ?use / --use and builds the component-variant swap map
  since.py         the SINCE LAST CONTEXT block of `drift context`
  skill_install.py copies the packaged skill into a Claude Code skills dir (paths injected, no env reads)
  skill/           SKILL.md + references/ — the /drift skill, package data installed by `drift skill install`
  data/            schema.sql, migrations/, system.md template
  db/              connection + schema init, split by domain: entities, variants, elements,
                   prefs, deltas, positions, screen_types, quality (scan cache), conditions,
                   notes, flows, context_reads; migrate.py upgrades older DBs. SQL lives here, nowhere else.
  analysis/        scan (selectolax), css (tinycss2), lint, inspect (layout checks over measured
                   page facts), screen_links, screen_types, var_scope — str -> result functions;
                   var_scope asks the browser which elements a selector hits
  capture/         browser.py — every headless-browser job (screenshots, lint matching), through Playwright
  server/          Starlette app run by uvicorn: app.py (routes, origin check, serve()), api.py (JSON
                   endpoints), static.py + inline.py (design files: includes, elements.css), sse.py
                   (live reload via watchfiles), liveness.py (per-project server lock)
  cli/             Typer app: common.py (command wrapper), cmd_*.py per command group
                   (cmd_skill.py: `drift skill install`), resolve_view.py, render.py (Rich; owns all terminal output)
  ui/              index.html, css/, js/ — native ES modules, hash router, no build step
```

## Internals

Mechanics moved out of the `/drift` skill (`drift/skill/SKILL.md`) into its `references/` to keep it short.

**Capture.** `drift screenshot` drives Playwright's Chromium: load the page, wait for the network to go idle (at most 5 s, so the dashboard's API fetches land), apply `--class`/`--js`, then save the viewport or the `--element` box. `--use FILE` goes through the server's `?use=` swap and saves `variant_<id>+<uses>.png` (several uses sorted and joined with `+`; a folder stays in the name, `a/card.html` → `a__card`; e.g. `variant_<id>+compose-v2.png`), never the plain capture. `--route` loads `/?capture=1#/<route>`: the `capture` flag turns off the dashboard's SSE connection, which would otherwise keep the network busy for the whole 5 s.

**The server is per project.** Each project runs its own server (`.drift/server.pid` holds an flock, `.drift/server.json` the port); a second `drift serve` in the same project reports the running one, and different projects run side by side, each auto-picking a free port from 7842 up. `drift serve --status` prints the URL for the current project. `--route` needs that server running and fails with a plain error otherwise; a design-file capture with no server falls back to `file://` (with the usual "drift params unresolved" warning).

**Lint selector mapping.** Lint loads the design file (`file://`) in Playwright's Chromium, once per process, and runs each var()-using rule's selector through `querySelectorAll` on the live page, after scripts ran. User-action states (`:hover`, `:focus`, ...) and pseudo-elements are stripped first. Nested `&` rules are not matched. Inline `style=""` uses are matched by the attribute's text. Without the browser, lint still runs with generic hints.

**Script scan.** data-drift inside `<script>` is scanned: markup strings (`innerHTML`, template literals), `setAttribute('data-drift', 'role/variant')`, `el.dataset.drift = 'role/variant'`. Interpolated keys (`${...}`) are ignored, and a `data-drift="..."` written inside a `//` line comment is scanned as if live.

**Dashboard.** Elements page: params are editable inline, resolved preferred defaults sit alongside, and a live grid shows every screen using that identity. Typing updates the preview iframes instantly (no network round-trip); committing sends one `PATCH`. Live reload runs over SSE: design file edits reload the page; an element param write swaps just the `elements.css` link (no full reload, scroll position kept).

## Development

Contributors use [uv](https://docs.astral.sh/uv/). Users install with the command in Install above.

```sh
uv sync                                                  # create .venv from pyproject.toml
uv run playwright install chromium                       # once: the browser for screenshots and tests
uv run python tests/run.py                               # all tests, one process per module in parallel (~40 s); module names as args run only those
uv run python -m unittest discover -s tests -t .         # all tests, sequential (~100 s)
uv run --project <repo> drift serve                      # dev server, run from a scratch project dir
```

Run the dev server from a scratch project (`uv run --project <repo> drift init` once), not a real project. Servers are per project and pick a free port, so no `HOME` override is needed; `drift serve --status` prints the URL. Do not run `install.sh` against your real `~/.drift` while developing.

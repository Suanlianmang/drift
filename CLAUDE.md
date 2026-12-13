# drift — Claude Context

## Project
Design exploration tracker. Terminal tool installed at `~/.drift/` (uv venv + `bin/drift` wrapper). Per-project data in `{project}/.drift/` (DB, design files, screenshots, system.md). Dependencies live in `pyproject.toml` (Playwright, Starlette/uvicorn, Typer/Rich, selectolax, tinycss2, ...). Full rewrite of the tool formerly named "folio" — no migration path from old `.folio/` data.

## Key Files
- `drift/paths.py` — the only path source; `configure(cwd)` resets every constant
- `drift/clock.py` / `drift/ids.py` — the only time / randomness sources
- `drift/db/` — all SQL, split by domain: `entities.py`, `variants.py`, `elements.py`, `prefs.py`, `deltas.py`, `positions.py`, `screen_types.py`, `quality.py`; `migrate.py` upgrades older DBs
- `drift/analysis/` — str -> result functions (`scan.py` via selectolax, `css.py` via tinycss2, `lint.py`, `var_scope.py`, `screen_types.py`); no file or browser I/O
- `drift/capture/browser.py` — every headless-browser job (screenshots, lint's selector matching), through Playwright Chromium
- `drift/server/` — Starlette app under uvicorn: `app.py` (routes, origin check, `serve()`), `api.py` (JSON endpoints), `static.py` + `inline.py` (design file serving: component includes, elements.css injection), `sse.py` (live reload via watchfiles + sse-starlette), `liveness.py` (per-project flock in `.drift/server.pid`; port in `server.json`)
- `drift/cli/` — Typer app (`drift.cli:cli_main`); `common.py` (command wrapper, root `--json`), `cmd_*.py` per command group, `render.py` (Rich; owns all terminal output)
- `drift/skill/` — the packaged skill (SKILL.md + references/); `drift/skill_install.py` copies it atomically; `drift/cli/cmd_skill.py` is `drift skill install`
- `drift/ui/` — native ES modules, hash router, no build step
- `install.sh` — needs uv; builds a venv at `~/.drift/venv`, installs drift into it, runs `playwright install chromium`, writes the `~/.drift/bin/drift` wrapper, then runs `drift skill install` when the Claude config dir exists. `skill-install.sh` is a permanent shim (old CLIs curl it) that execs `drift skill install`. `get.sh` runs it against the GitHub main tarball. Re-running either is the update path.

Test the skill install with `uv run drift skill install --dest <scratch>/skills/drift` (never the default destination, which is the real `~/.claude`).

**Do NOT run `install.sh` against the real `~/.drift` during dev work unless explicitly asked — dev-test via a scratch project dir instead. Dev server runs direct from the repo.**

## Spec
`drift/skill/` (SKILL.md + references/) = the drift skill, shipped in the package, installed by `drift skill install` into `${CLAUDE_CONFIG_DIR:-~/.claude}/skills/drift/`; behavioral source of truth. Test and skill disagree → skill wins (the reference files hold exact behavior), unless the change deliberately updates the skill too. `README.md` = user-facing overview.

## Tests
Stdlib `unittest` — pytest NOT installed. From repo root (uv project; `uv sync` once, and `uv run playwright install chromium` once for the browser):
- All, parallel (188 tests, ~40 s): `uv run python tests/run.py` — one `python -m unittest tests.<module>` process per module, concurrently; prints time + result per module, failing modules' output, non-zero exit on failure. Optional module names as args (`uv run python tests/run.py test_flow_links`).
- All, sequential (188 tests, ~100 s): `uv run python -m unittest discover -s tests -t .`
- One module: `uv run python -m unittest tests.test_end_to_end -v`
- One class / test: `uv run python -m unittest tests.test_board_push.<Class>.<test_name>`

Twelve modules: `tests/test_inspect_rules.py` (drift inspect rules over hand-built page facts, no browser), `tests/test_inspect_cli.py` (drift inspect / screenshot's inspect line in real Chromium), `tests/test_context_since.py` (context SINCE LAST CONTEXT block), `tests/test_flow_links.py` (flow arrows derived from real links), `tests/test_board_verdicts.py` (board verdict / chosen / status / review deltas over the real API and CLI), `tests/test_schema.py` (fresh schema.sql == every migration from empty; v14 -> v15 upgrade keeps data), `tests/test_conditions.py` (screen context + approval conditions: approve/dedup/atomic failure, finalise gate on CLI and API, API validation, delete cleanup; real CLI + server), `tests/test_component_use.py` (`?use=` / `--use` component-variant swap: nested includes, HTTP 400 errors, screenshot/inspect CLI contract; real CLI + server, Chromium for capture), `tests/test_notes.py` (review and handoff notes over the real CLI and API, and how they reach `drift context`), `tests/test_skill.py` (packaged /drift skill content contract, `drift skill install` over the real CLI: legacy command cleanup, re-install, foreign-dest `--force` guard, default dirs from `CLAUDE_CONFIG_DIR`, foreign legacy kept), `tests/test_board_push.py` (board drag/push rules in headless Chromium; harness pages in `tests/js/`) and `tests/test_end_to_end.py` (real `python -m drift.cli` subprocesses in a temp project: init → screen-type add → screens add → serve → GET design → screenshot → serve --stop).

Isolation: tests run in a temp project dir and never touch the real `~/.drift` or a real project's `.drift/`. Servers are per project, so a test server does not collide with a dev one.

## UI Conventions

**Hints (mandatory):** every icon/symbol-only button, and every control with a keyboard shortcut, carries a hint via `data-tip="Label"` plus `data-key="F"` when it has a shortcut (space-separated for several keys). `drift/ui/js/hint.js` (installed once in `main.js`) renders them; optional `data-tip-place="above"` for controls near the bottom edge.
- Never use native `title=` or a per-component `::after` tooltip.
- New shortcut bound in a keymap → add `data-key` to its button and a row to the board `?` help card in the same change.
- Plain text buttons with no shortcut need no hint (their label already says it).

## UI Verification (mandatory)

After ANY change to `drift/server/` or `drift/ui/` code (CSS, JS, HTML):
1. Start server against a scratch project. Run from inside the repo (captures repo root before `cd`). Servers are per project (`.drift/server.pid`, `server.json`), and `drift serve` auto-picks a free port from 7842 up (a foreign server may hold 7842), so no `HOME` override is needed.
   ```
   export REPO="$(git rev-parse --show-toplevel)"
   mkdir -p /tmp/drift-dev && cd /tmp/drift-dev
   uv run --project "$REPO" drift init     # once per scratch dir; creates .drift/ (DB, design/, screenshots/, system.md)
   uv run --project "$REPO" drift serve &  # runs the repo code, not ~/.drift
   uv run --project "$REPO" drift serve --status   # prints the URL
   ```
   `curl -s -o /dev/null -w "%{http_code}" <url>/` → 200. Stop with `drift serve --stop` (same `--project`). Drop HTML into `/tmp/drift-dev/.drift/design/` to have something to view.
2. Use built-in browser preview to screenshot the URL from `drift serve --status`
3. Navigate to the affected section, take screenshot, verify visually
4. Only report done after confirming the UI looks correct

Do NOT report a UI fix as done without taking a screenshot first.

---

## Planned Features

### Collaboration / Context
- **Constraint spec per screen** — target viewport, device, context attached to each screen
- **Approval with conditions** — approve but attach conditions ("desktop only, mobile TBD")
- **Review thread per item** — simple note thread living next to the file

### Visual Feedback for Claude (core problem)
Claude edits UI blind → wrong assumptions → slow iteration. Solutions in priority order:

1. **Screenshots in chat (now)** — user pastes screenshot → Claude reads image → sees actual output
2. **`drift screenshot` (shipped)** — Playwright Chromium (`capture/browser.py`) captures the served design file, saves to `.drift/screenshots/`. Claude reads with `Read` tool. `--element <selector>` captures just that element's box.
3. **Playwright MCP (later)** — wire Playwright MCP server → Claude gets `browser_navigate`, `browser_screenshot`, `browser_evaluate` → can open `localhost:7842`, inspect computed CSS, verify layout autonomously without user involvement

### Other
- Responsive/viewport previews (design at multiple sizes)
- Handoff notes attached to approved designs

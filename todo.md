# drift — todo

## Review fixes (2026-12-12, from the four review agents) — priority order

### P1 Enforce the approval gates (CLI + board)
- [x] `set-status approved` refuses without a rationale (board Status menu asks for one)
- [x] `finalised` locks: variants, fields, log/change, flow steps refused until status goes back

### P2 Security
- [x] `server/inline.py`: include hrefs resolved via `static.resolve_within`; parse with selectolax (unquoted href is missed today)
- [x] `db/elements.py:140` `set_param`: names `[A-Za-z0-9_-]+`, reject `{};` in values (CSS injection into elements.css)

### P3 Data and crash bugs
- [x] Removing / moving the selected variant leaves `selected_file` dangling (`db/variants.py:158,173`); move also skips `clear_na_in`
- [x] `sqlite3.IntegrityError` uncaught → traceback (`set-parent --parent 99`, `components link --screen 99`) and API 500 (`name: null`)
- [x] Flow step/edge API ignores `{id}` in path (`api.py:208,223`)
- [x] Unknown id: `screens change --id 999` writes an orphan delta; `add-variant` copies the file before the id check
- [x] `sse.py:54` symlink outside design dir kills live reload silently
- [x] `drift serve` runs a `-c` subprocess, ignores its exit code (server re-running migrate → P4 boundary work)
- [x] `screenshot --class` splits on the first colon; no-colon spec silently ignored
- [x] lint motion/weight regexes run over raw HTML, not CSS; banned "todo" matches "mastodon"
- [x] `elements approve --scope role` with a bare role → "not found" (drift.md fixed: bare role is unapprove-only)
- [x] Uninitialised `screens list` → raw traceback instead of "run drift init"

### P4 Delete dead code (~880 lines)
- [x] Unused API routes (`/api/status`, `/api/screen-types`, POST `/api/{kind}`, variant PATCH/DELETE/POST, link-screen DELETE, deltas POST, `/system.md`, screenshot upload) + async/sync split helpers
- [x] elements.css cache; `:memory:` machinery; `rows_to_dicts`
- [x] Dead fns: `get_screen_tree`, `resolve_param`, `list_deltas_since`, `flows.get_graph`, `check_token_only`, `_file_hash`, `remove_variant` alias
- [x] Scan data never read: `shingle`, `structural_signature`, `text_tokens`, `tag_count`, `in_script`; `elements.status`; `variants.screenshot`
- [x] SQLite <3.35 RETURNING fallback; `analysis/variant_ids.py`; duplicate error helpers in `cmd_top.py`
- [x] `tests/test_list_order.py`: keep only the fresh-vs-migrated schema test
- [x] Boundary fixes: SQL outside `db/` (cmd_quality, api stamp); `var_scope` launching the browser; server `print()`; dead constants in `paths.py`; mixed timestamp formats

### P5 UI overlaps
- [x] Components caption pill overlaps next name (captions clamp to frame + gap, name ellipsizes)
- [x] Elements group heads overlap tiles with sheet open (`.kind-head` top)
- [x] Elements: tile meta line touched the next row's caption below ~85% zoom: rowGap 96, meta fades out below 62%
- [x] `elements list` / `show` crashed (KeyError `status`, left over from P4 dropping `elements.status`)
- [x] Long tile titles overflow (`.tile-cap`)
- [x] Flow step names truncated by invisible `.cap-tools`
- [x] Help card covers top pill at 1024x768 (capped height, scrolls)
- [x] Zoom pill slides under side sheet (centres left of the sheet)
- [x] Add-step menu covers its own pill (menus open above when no room below)

### P6 UI: design rules and consistency
- [x] Destructive actions into ⋯ (remove arrow, arrow ✕, value ✕)
- [x] Elements bottom pill: filters moved into one Filter menu (All ▾), pill now fits beside the sheet at 1024
- [x] Element sheet: add row behind "+ Value"; per-value ✓ and scope dropdown folded into one Approve ▾ menu (all values or one, at element / role / global)
- [x] Hide Tidy instead of disabling; step sheet buttons split left/right, drop "Open screen"
- [x] One status renderer (5 styles today); caption click opens sheet on both boards; "Used in" chips stretch
- [x] Empty flow: grey board, tile says "no variant", Play enabled
- [x] Arrow labels not clickable (already worked); `title=` on element sample chips; `1` missing from two help cards
- [x] button/primary sample text contrast; mobile flow lane has no names; diff rows repeat role

### P7 drift.md ↔ code
- [x] `tree --full`: rationale, every variant, last 3 changes, for screens, components and flows
- [x] Inline `style="--x"` override: scan no longer imports it into the element; lint flags it (`inline-override`) and suggests a fork
- [x] Lint list missing `no-raw-motion`, `weights`, `banned-phrase`; `serve --restart` blocks; `[speculative]` wording; reuse count
- [x] README says drift produces `system.md` decisions — it doesn't; `docs/notes/constraints-and-conditions.md` stale (now marked stale with what changed)

### P8 Feature cuts (owner decides)
- [x] (#49) Merge six `set-*` into one `set`; `change` into `log`; 3× `record-outcome` into one; `show` into `context`; `resolve` into `lint`
- [x] (#49, rest in this PR: `elements list`, `context --new-screen` cut; `elements resolve` → `lint --resolve`; `tree --full` kept) Cut: `list` ×3, `elements list/usage`, `tree --full`?, `context --new-screen`, `flag-variant`, `move-variant`, `set-parent`, `--usage`, `--ui-description`, `--notes`, flow hypothesis/focus
- [x] (#49) Component usage from scan only (drop manual link)
- [x] Gaps (done in the 2026-12-13 queue): board verdict/note per variant reaching Claude; "since last turn" in context; Differences/Styles on screens board

## Queue (2026-12-13, in order)
- [x] Gap 1: board verdicts (keep / revise / drop + note) as deltas; board choose / status / needs-review logged too
- [x] Flow arrows from real links: arrows = `/screen/` links scanned per step file, per screen type; label = link text (else aria-label; several → first + count). Drop `flow_edges`, drag-to-draw, arrow sheet, "not wired", Play's unwired bar. Screen twice → link goes to nearest later step of that screen, else earliest
- [x] Gap 2: "since last turn" in context. Marker per entity: `context_reads(entity_type, entity_id, read_at)`, stamped by each `drift context --type T --id N` (project-wide `drift context` → `entity_type='project'`). SINCE LAST CONTEXT block at the top: board deltas newer than the stamp, variants added/removed, design files modified since (mtime → "edited outside drift"), `set` edits to elements the entity uses. Nothing new → one line; first read → block skipped. Project-wide context gets the block too (board actions across all entities). `--json`: `since` key
- [x] Gap 3: Styles and Differences on the Screens board variant sheet (same modules as Components: variant-styles.js, variant-review.js). Styles: element groups collapse when more than 5. Differences: against the chosen variant of the same screen type; none when it is the chosen one or the type has none. No States, no Widths

## Next: freeform flow layout (start in a new session)
The flow board places steps on one fixed grid shared by every lane (`flowGrid` in `drift/ui/js/board/layout.js`, placed by `layout()` in `flow.js`). PRs #57/#58 only changed which cell a step gets, so the owner's flow (flowdev, http://127.0.0.1:7844/#/flow?id=1: Search → Checkout → Home, Profile with no links) looked the same. At the owner's window (~1210×650 CSS px, Fit ≈ 7%) #58 also made it worse: captions are clamped to the frame width, so mobile captions show only the step number, and the "no links" tag (hidden under 150px) shows nowhere.
- [x] Replace the fixed grid with a freeform automatic layout (no dragging): gaps sized from measured caption and label widths at the fit scale (`flowPlace` in layout.js); arrow labels no longer hide on a zoom threshold, only when they would overlap a frame or another label
  - each lane spaced by its own screen size (mobile compact, desktop wider); no columns shared across lanes
  - gaps just wide enough for the arrow and its label, not a fixed pitch
  - linked steps left → right along the arrows; a branch sits just below its source, not snapped to a grid
  - steps with no links at the end of the row, after a wider gap, tagged "no links"
  - captions use the room up to the next step, so names (and tags) show
  - owner's flow should read in both lanes: Search → Checkout → Home, gap, Profile
- [x] Owner follow-up: tree rows (a chain runs across; each further link starts its subtree on new rows below), steps with no links on their own row under the arrows, bands trimmed per lane, layout sized to the lanes' width fit; the board opens at its top and scrolls for the rest
- [x] Verify at the owner's window size (Playwright viewport ~1210×650, Fit zoom) as well as 1440×900, on the owner's flow, before calling it done
- Caption-width WIP stash dropped (superseded)

## Flow board follow-ups (2026-12-13)
- [x] F (Fit) fits the lanes' width (the view the board opens at), not the whole board
- [x] Desktop "Back to search" (Checkout → Search): a back arrow leaves the from-step's left edge, climbs the gutter on the target's side, enters the target's right edge; under-the-lane route only when that path is blocked

## Now
- [x] Help card: keys and mouse sections, aligned columns (#41)

## Next: tab-by-tab pass (same as Screens got)
Hints, alignment, missing pieces on list board and detail page.
- [x] Components (shares board code with Screens, so most fixes carry over) — sheet Used in
- [x] Flows — help wording, status text, variant rows match the screen sheet
- [x] Elements — help wording

## Open decisions
- [x] Two ⓘ icons on a board: frame-caption Details removed (caption click opens the sheet); top-bar Info stays
- [x] Phone: top-bar Info / `I` shows the board details as on desktop; a tap shows the tapped frame; closing the sheet deselects
- [x] Elements list tile: when the preview prints raw params, the meta line drops them
- [x] Element sheet: a sample that only prints raw params is hidden (the inputs list them)

## Planned features (each needs a design talk first; owner: after P8 and the open decisions)
- [x] Screen usage context + approval with conditions — locked spec: `docs/notes/constraints-and-conditions.md` (viewport/device = screen types, already done). One PR, in order:
  - [x] schema.sql (`screens.context`, `approval_conditions`, header fix) + migrate step v15 + `test_schema.UpgradeFromV14`
  - [x] `db/conditions.py` (leaf; all condition SQL); `db/entities.py`: `context` field (screens only), `conditions=` param, finalise gate, `_attach_extras`, delete cleanup
  - [x] `cli/cmd_entities.py`: `set --context` / `--condition`, `resolve-condition`; `cli/render.py`: context head block, tree lines, `entity_set`
  - [x] UI read-only: `inspector-parts.js` (Context row, open-count chip, Conditions section) + board/components-board/flow sheets; screenshot check
  - [x] drift.md edits (spec §7); `tests/test_conditions.py`; full suite green
- [x] Review note thread per design: `drift note add|resolve`, board Notes section (Info + variant sheet), OPEN NOTES / SINCE in context
- [x] ~~Responsive previews at several sizes~~ dropped (owner, 2026-12-13): screens are designed one variant per screen type, so screen-type lanes already show each size, and `drift screenshot` / `drift inspect --width` cover reflow checks. Rejected with it: a read-only ghost of the chosen variant in a screen's missing lane, until real use shows the need
- [x] Handoff notes on approved designs: note kind `handoff` (`--handoff`), HANDOFF block in context; approval conditions stay #70
- [x] Swap a component variant inside a screen, temporarily: render the screen with another variant of an included component (`<link rel="drift-component">`) without writing any file. Shipped as target-only: `?use=compose-v2.html` on `/design` and `/screen` (every included sibling variant of that component becomes it, all depths), `drift screenshot` / `drift inspect --use FILE` (needs the server), and a Try in section on the component variant sheet. Cut: compare lane, saved combos, verdicts on swapped views. Rejected with it: a working-set / "Recent" screens list (2026-12-13)
- [x] Claude inspects the served UI itself: `drift inspect` (computed styles, overflow / overlap / tap-target / contrast / console / request checks) and an `inspect:` line on every screenshot, instead of Playwright MCP

## Housekeeping
- [x] Stray old server on port 7842 stopped
- [x] `CLAUDE.md` tracked in git (owner, 2026-12-13)
- [x] `/drift` instructions as a packaged skill: `drift/skill/` (SKILL.md + references), `drift skill install` (version-matched, honours CLAUDE_CONFIG_DIR), asks before installing (2026-12-13)

## Done (this round)
- [x] Components and Elements: one board each, no detail page; live component frames; elements edited in place
- [x] Component tiles and board frames take their content's size
- [x] Unified hover hints with shortcut key chips (#35)
- [x] Top-bar Info / `I` always shows board details; frame ⓘ shows the variant (#36)
- [x] Tile `…` button centered (#37)
- [x] `Cache-Control: no-cache` for UI, screenshots, design files (#38)
- [x] Drag to reorder tiles on list boards, order saved (#39)
- [x] `-` `=` zoom, `[` `]` prev/next board, `?` help; help card grouped, `⇧T` style (#40)

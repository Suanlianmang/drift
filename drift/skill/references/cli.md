# CLI reference

Exact flags, output shapes and options. Read when you need a command's precise form.

## Schema upgrades

Every command and server start upgrades an older `.drift/design.db` after a backup to `.drift/design.db.bak-v<old>`; a failed step leaves it unchanged and names the step; a DB newer than drift is refused ("Update drift").

## `drift context --json`


## Screen types

A screen type is a named viewport size (`desktop 1280x800`, `mobile 375x667`), not a variant: every screen variant has exactly one, and is designed for that size. New projects start with `desktop` 1280x800. While the project has one type, new screen variants get it; with more than one, pass `--screen-type NAME` to `drift add-variant --type screen` or `drift screens add --file`, or drift refuses. `drift screenshot` uses the type's width and height unless `--width`/`--height` are given. Renaming or resizing a type keeps its variants. `drift screen-type rm` refuses while variants use the type (move them with `drift screens set-variant-type`) and for the last type. Components have no screen type; a flow shows each step at every type (see Flows).

A screen should have a variant for every screen type, or be marked N/A for the types it does not need (a cart drawer that only exists on mobile is N/A for `desktop`). `drift screens set-na --id N --screen-type NAME` marks it; `drift screens clear-na` removes the mark. `set-na` refuses while the screen already has a variant of that type, and adding a variant of that type later clears the mark. The board shows an N/A lane instead of the dashed "missing" one, and `drift context --type screen --id N` prints a coverage line such as `coverage: phone missing, tablet N/A, desktop ✓`: add the missing variants or mark them N/A.

---

## Commands

```bash
# Orientation
drift tree
drift tree --full              # full context: rationale, all variants, last 3 changes per item
drift context                                                # project-wide reuse briefing
drift context --type screen|component|flow --id N            # per-entity: what changed since last run, state, everything tried, open questions

# Notes (author claude; the user writes theirs on the board). Allowed at every status, finalised included
drift note add --type screen|component|flow --id N [--variant VARIANT_ID] [--handoff] "text"   # review note, or handoff with --handoff; --variant tags one of this item's variants (not for flows); 1-2000 chars
drift note resolve --id N                                   # note id (the n# in context)

# Screens / Components / Flows (same surface on all three, plus a few type-specific commands)
drift screens add --name "..." [--description "..."] [--file "file.html" [--screen-type NAME]]
drift screens set --id N [--status exploring|approved|finalised] [--rationale "..."] [--description "..."] [--name "..."] [--hypothesis "..."] [--focus "..."] [--context "..."] [--condition "..."]...   # any combination, at least one; flows have no --hypothesis/--focus; --context: screens only; --condition: only with --status approved
drift screens delete --id N
drift screens select-variant --variant-id N
drift screens select-variant --id N --file "filename.html" [--rationale "..."]
drift screens remove-variant --variant-id N
drift screens set-variant-type --variant-id N --screen-type NAME     # screens only
drift screens set-na --id N --screen-type NAME           # screens only: no variant of this type needed
drift screens clear-na --id N --screen-type NAME         # screens only
drift screens needs-review --id N
drift screens clear-needs-review --id N
drift screens resolve-condition --condition-id N [--waive] [--note "..."]   # close an approval condition (all three types)
drift screens set-variant-rationale --variant-id N --rationale "..."
# (same surface for `components`; components also take --force on `add`. `flows` share the entity
#  commands (add/set/delete/needs-review) but have no variants: see Flows below)
drift record-outcome --delta N --outcome accepted|rejected|revised

# Flows: steps (screens, a screen may appear more than once); the arrows are the /screen/<id> links in the step files
drift flows add --name "Checkout"
drift flows add-step --id N --screen N [--after STEP]        # no --after: last
drift flows move-step --step STEP --to K                     # K = place in the order, 1 = first
drift flows rm-step --step STEP
drift context --type flow --id N                             # steps with ids, the arrows per screen type (from the links, labelled with the link text), links off the flow

# Element identities (data-drift="role/variant")
drift scan [--force]
drift elements show --key role/variant
drift elements add --role R --variant V
drift elements set --key role/variant --param P --value V
drift elements unset --key role/variant --param P
drift elements approve --key role/variant [--param P] [--scope element|role|global]
drift elements unapprove --param P --scope element|role|global [--key role/variant]
# unapprove --scope role also accepts a bare role for --key (e.g. --key button); approve needs role/variant (it copies that element's value)
drift elements fork --from role/variant --variant V --reason "..."
drift elements delete --id N

# Scan and lint
drift lint [--file f.html]          # also auto-summarized by log/screenshot
drift lint --resolve --file f.html [--line N] [--var x] [--unresolved]
# --var takes the bare name ("radius") or the dashed form ("--radius")

# Screen types (names: a-z, 0-9, -)
drift screen-type add NAME WxH             # e.g. drift screen-type add mobile 375x667
drift screen-type list
drift screen-type edit NAME [--name NEW] [--size WxH]
drift screen-type rm NAME

# Logging
drift log --type screen|component|flow --id N [--outcome accepted|rejected|revised] "what changed and why"
drift log --type screen|component|flow --id N --variant-id N [--outcome ...] "what changed and why"
drift log --type screen|component|flow --id N --target "..." [--from "..." --to "..."] "why this change"

# Shared
drift add-variant --type screen|component --id N --file "file.html" [--label "..."] [--rationale "..."] [--screen-type NAME]
drift add-variant --type screen|component --id N --from-variant-id N [--label "..."]   # copy an existing variant's file (and its screen type)
# Note: --file (here and on `screens|components add`) accepts absolute paths or paths with a directory — drift copies the file into .drift/design/ automatically. A bare name must already be in .drift/design/ (drift warns if not)
drift screenshot --type screen|component --id N [--width W] [--height H]
drift screenshot --variant-id N                                                      # capture a specific variant (plain id)
drift screenshot --type screen --id N --class ".selector:classname"                  # add class before capture (repeatable)
drift screenshot --type screen --id N --js "document.querySelector(...).classList.add('expanded')"
drift screenshot --type screen --id N --use compose-v2.html                           # render with that component variant swapped in (repeatable; server must be running; writes variant_<id>+compose-v2.png, several uses sorted and joined with +, never the plain capture)
drift screenshot --route elements                  # capture a dashboard page (server must be running)
drift screenshot --route "#/elements?key=button/primary"
# --use needs the screen (or host file) to include a variant of that component, at any include depth; two --use of the same component, a non-variant file, or --use with --route is an error (exit 1)
# screenshot (non-route) ends with `lint:` and `inspect:` lines; inspect measures the rendered page (overflow, clipped text, overlap, small tap targets on mobile, contrast, console errors, failed requests)
drift inspect --type screen|component --id N [--width W] [--height H]                 # or --variant-id N; read-only, exit 0 even with issues
drift inspect --type screen --id N --selector ".card" --prop letter-spacing             # extra rows: box + computed styles (repeatable; data-drift elements are always rows)
drift inspect --type screen --id N --class ".selector:classname" --js "..."             # apply before measuring, as screenshot does
drift inspect --type screen --id N --use compose-v2.html                                # measure the page with that component variant swapped in (repeatable; server must be running)
drift serve [--port N]             # per project; auto-picks a free port from N (default 7842) up; runs in the foreground (blocks)
drift serve --status               # this project's URL, or "not running" (exit 1); `drift --json serve --status` gives {state, port, pid}
drift serve --stop
drift serve --restart             # stops the running server, then serves in the foreground like `drift serve`
drift update
drift --version                      # print the installed version (`drift --json --version` gives {version}); works outside a project

# --json is a root option, placed before the command: drift --json context --type screen --id 1
```

## Screenshot options

A screen variant is captured at its screen type's size unless `--width`/`--height` are given (components: 1280x800). `--class SELECTOR:CLASSNAME` (repeatable) adds a class to an element before capture. `--js JS` runs JS in the page before capture. `--element SELECTOR` captures just that element's box. Combine freely. `--use FILE` (repeatable) swaps a component variant into the screen for the capture (see Component reuse); `data.use` lists the files in `--json` output. The HTML file is never touched; the browser applies them at capture time.

```bash
drift screenshot --type screen --id 1 \
  --class ".list-pane:select-mode" \
  --js "document.querySelector('#headerControls').style.display='none'"
```

`--route` captures a dashboard page (the elements board, an element's sheet, anything behind a `#/...` hash route) instead of a design file. `--route` needs this project's server running (`drift serve`). Without the server, design files are captured from `file://` with drift params unresolved (the command warns).

## Updating drift

`drift update` reinstalls the CLI (its dependencies, Chromium) and the skill that matches it. To reinstall only the skill, run `drift skill install` (honours `CLAUDE_CONFIG_DIR`; refuses to overwrite a skill directory drift did not write unless `--force`).

## Workflow semantics (exact)

The exact behaviour behind the loop and lifecycle in SKILL.md: what `drift context` reports, how outcomes, verdicts, notes, approval, conditions and finalising behave.

### Context, SINCE and notes

**Read `SINCE LAST CONTEXT` first** (top of the output, right under the header). It lists what changed since your previous `drift context` for this item: board verdicts (Keep / Revise / Drop with notes), choices, status and needs-review changes, variants added, notes the user added (`note  n#4 [v2]: ...`) or resolved (`resolved  n#2: ...`), design files `edited outside drift` (the user hand-edited them: reread before you change them, and keep their edits), and element params the user set. React to each before generating: act on a Revise or Drop note, and do not undo a hand edit. `Since last context: no changes.` means nothing moved; no block means this is the first read. Each run stamps the time, so the next run reports only newer changes. Removed variants are not reported. `--json` carries the same data under `since` (null on the first read): `last_read_at`, `board`, `variants_added`, `files_edited`, `element_edits`, `notes_added`, `notes_resolved`.

Then read **`OPEN NOTES (k)`** (every unresolved note on the item: `n#4  review  [v2]  user  — header too tall  (Dec 12)`) and **`HANDOFF`** (every handoff note, resolved ones marked ✓). Open notes are the user's standing feedback: act on them, then `drift note resolve --id N`. A note you resolve is not reported back; one the user resolves is. Notes are free-form; they are separate from approval conditions, which say what an approval does not cover and block finalising. `--json` adds `notes` (all notes of the item).

### Outcomes, verdicts, hypothesis, focus, context

**User gives feedback on a result** → record the outcome immediately (unless it came as a board verdict, already recorded; see below). Find the delta ID from `drift context --type T --id N` or the line `drift log` printed. Outcomes are the project's memory: `drift record-outcome --delta N --outcome accepted|rejected|revised`.

**Board verdicts** — the board writes verdict, chosen, status and review deltas (detail: `references/board.md`). Treat a board verdict exactly like user feedback: the outcome is already recorded, so do not `record-outcome` again.

**Hypothesis, focus and usage context** — set them when first working on an item or when the user states a goal or how the screen is used:

```bash
drift screens set --id N --hypothesis "what we believe and want to test" --focus "which part of the design to focus on" --context "how and where it is used"
```

Hypothesis = what you're trying to prove. Focus = where to concentrate. Context = the situation of use (screens only), e.g. "one-handed, outdoors, glare"; viewport and device are screen types, not context. If either is missing and there are 2+ variants or changes, ask the user for them before continuing.

**Stuck or asked for next steps** → read the recent changes and outcomes in `drift context --type screen --id N`, then propose 1-3 focused next changes grounded in that history.

**Re-orienting after a gap** → `drift context --type screen|component|flow --id N` outputs current state, everything tried, and open questions (changes with no outcome). Use it instead of asking the user to recap.

### Approving, conditions, finalising, needs-review

**Approving** — user selects a variant:

```bash
drift screens select-variant --variant-id N          # by ID
drift screens select-variant --id N --file "f.html"  # by filename (when ID unknown)
drift screens set --id N --rationale "why this variant won" --status approved
```

Rationale is mandatory before `--status approved` (drift refuses without one); if missing, ask the user first. `select-variant` carries the chosen variant's own rationale onto the parent when the parent has none yet — pass `--rationale` to override.

**Approving with conditions** — when the user approves only part of it ("desktop only, mobile TBD"), record each open point as a condition in the same command:

```bash
drift screens set --id N --rationale "why" --status approved --condition "desktop only" --condition "mobile TBD"
drift screens resolve-condition --condition-id N --note "how it was settled"
drift screens resolve-condition --condition-id N --waive --note "why it no longer applies"
```

`--condition` (repeatable) only goes with `--status approved`; re-running it on an approved item adds new conditions and skips ones already open. Never write a condition into the rationale. Open conditions stay when the status goes back to exploring, show in `drift context` and `drift tree`, and close only through `resolve-condition`.

**Finalising** — locked: drift refuses new variants, selections, field edits, `log` and flow edits until the status is set back to `approved` or `exploring` (rationale must already exist); drift also refuses while any condition is open: resolve or waive each first (there is no override):

```bash
drift screens set --id N --status finalised
```

Before finalising, check the design's empty, overflow, error and loading states.

**Needs-review handoff** — when a design needs human judgment, run `drift screens needs-review --id N` (the dashboard highlights it). Clear it with `drift screens clear-needs-review --id N` when resolved.

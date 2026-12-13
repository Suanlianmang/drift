# /drift — Design Exploration Session

Run through these steps in order on every invocation.

---

## Step 1 — Check drift CLI is installed

Run `drift --help`.

- Works → skip to Step 2.
- `command not found` or any error → install automatically, then tell the user: "drift CLI installed. Continuing setup."

```bash
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash
source ~/.zshrc 2>/dev/null || source ~/.bashrc 2>/dev/null || true
```

## Step 2 — Check project is initialized

Run `drift tree`. If it errors, run `drift init`. Every command and server start upgrades an older `.drift/design.db` after a backup to `.drift/design.db.bak-v<old>`; a failed step leaves it unchanged and names the step; a DB newer than drift is refused ("Update drift").

## Step 2.5 — Ensure server is running

```bash
drift serve --status
```

- Exit 0 (prints the dashboard URL) → running, skip.
- Exit 1 (`not running`, or `starting, retry`) → start in background if not running: `drift serve & sleep 1`.

Do not tell the user unless the server was just started. If started, run `drift serve --status` and say: "Dashboard running at <the URL it prints>"

## Step 3 — Orient

Run `drift tree`: one-shot project overview; use it before touching anything. Variations:

- `drift context` — project-wide reuse briefing (preferred defaults, elements, components, recent outcomes, in that order), with the same `SINCE LAST CONTEXT` block at the top: board actions on any entity and element params set by hand since the previous project-wide run (no file scan).
- `drift tree --full` — use when resuming after a gap: adds rationale, all variants, and last 3 changes per item.

Read `.drift/system.md` for global rules.

## Step 4 — Report to user

Brief summary from `drift tree`: count by type and status (exploring / approved / finalised); items flagged needs-review; approved items with open conditions; items with 2+ variants ready for decision; items with no variants yet. Keep it short. User directs next steps.

---

## The element identity system (core mechanism)

Shared visual properties live in **element identities**, not in each HTML file. Mark reusable elements with `data-drift="role/variant"`:

```html
<button data-drift="button/primary">Save</button>
<button data-drift="button/danger">Delete</button>
```

The server auto-injects a generated `/drift/elements.css` into every served design file, with one `[data-drift="role/variant"]{--param:value;...}` block per identity. Never link it manually. Design files consume values via `var(--param)`:

```css
[data-drift="button/primary"] { border-radius: var(--radius); }
```

Changing a param on the identity ripples to every screen using it.

Never write a `var()` fallback (`var(--radius, 8px)`). A missing param must visibly break in the screenshot, not silently render a hardcoded value. `drift lint` flags every fallback (`var-fallback`). Fix it by setting the value on the element: `drift elements set --key role/variant --param radius --value 8px`. Params are defined only on `[data-drift]` elements and inherit to descendants, so page-level values (body background, base text color) need a tagged ancestor, e.g. `<body data-drift="surface/page">`.

`drift lint` also flags every `var(--x)` no drift source defines for the file (`unregistered-param`, one per name): x must be a param on one of the file's data-drift elements, or a role/global pref. Declaring `--x` in the file's own CSS doesn't count — register it with `drift elements set`. Files with no data-drift element get no drift params at all.

Lint names the data-drift key governing each flagged var() by loading the file in a real browser and asking which elements the rule's selector (or the inline style) lands on, scripts included. `:hover`-style states and `::before`-style pseudo-elements are ignored when matching. If no element governs the var, lint says to tag the element first; if the selector matches nothing (a class only JS adds later, a nested `&` rule), it lists the file's keys. To see what every var() resolves to: `drift lint --resolve --file f.html [--line N] [--var x] [--unresolved]`.

data-drift inside `<script>` is scanned too: write literal keys (no `${...}` interpolation). After upgrading drift, run `drift scan --force` once. `drift scan` otherwise runs automatically on server start and after add-variant.

**Approving is deliberate.** `elements set` changes the live value; it becomes a preferred default only on `elements approve --scope element|role|global`. Preferred values resolve element → role → global; `elements show` flags when an element's current value has drifted from its resolved preference. Undo with `elements unset` (live value) / `elements unapprove` (preferred default) — never raw SQL.

**Per-instance override → fork, don't hardcode.** An inline `style="--radius:0"` beats the attribute selector and works, but `drift lint` flags it as a divergence and suggests `drift elements fork --from button/primary --variant danger --reason "..."`, which keeps the override discoverable and reusable.

---

## Before every design iteration — mandatory pre-flight

Before touching any HTML file, run `drift context --type screen|component|flow --id N`. Then **respond to the output before generating anything**:

0. **Read `SINCE LAST CONTEXT` first** (top of the output, right under the header). It lists what changed since your previous `drift context` for this item: board verdicts (Keep / Revise / Drop with notes), choices, status and needs-review changes, variants added, notes the user added (`note  n#4 [v2]: ...`) or resolved (`resolved  n#2: ...`), design files `edited outside drift` (the user hand-edited them: reread before you change them, and keep their edits), and element params the user set. React to each before generating: act on a Revise or Drop note, and do not undo a hand edit. `Since last context: no changes.` means nothing moved; no block means this is the first read. Each run stamps the time, so the next run reports only newer changes. Removed variants are not reported. `--json` carries the same data under `since` (null on the first read): `last_read_at`, `board`, `variants_added`, `files_edited`, `element_edits`, `notes_added`, `notes_resolved`.

   Then read **`OPEN NOTES (k)`** (every unresolved note on the item: `n#4  review  [v2]  user  — header too tall  (Dec 12)`) and **`HANDOFF`** (every handoff note, resolved ones marked ✓). Open notes are the user's standing feedback: act on them, then `drift note resolve --id N`. A note you resolve is not reported back; one the user resolves is. Notes are free-form; they are separate from approval conditions, which say what an approval does not cover and block finalising. `--json` adds `notes` (all notes of the item).
1. **State constraints** — which patterns from hypothesis, focus, usage context, open conditions, global rules, and recent changes apply. Be explicit: "The hypothesis is X. The focus is Y. It is used Z. Still open: W. These recent rejections apply: V." `CONTEXT:` is how and where the screen is used: design for it (touch targets, contrast, reading distance). `OPEN CONDITIONS` name what the approval does not cover yet: work on them, and do not undo what was approved.
2. **State the test** — what specific thing is this iteration testing?
3. **Only then** write or modify HTML.

Not optional. Generation without grounding is drift (the failure mode this tool is named after). If you cannot state the constraints and the test, reread the full `drift context --type T --id N` output first. If the context ends with `--- GENERATE AGAINST THIS ---`, that is a hard stop — respond to it before proceeding.

Also check the components in `drift tree` and `drift context`. Never reimplement a component or visual pattern that already exists as approved.

**First iteration rule:** If no HTML file exists yet for this item, skip context, write the HTML first, then run context on the next pass.

---

## After every design iteration — mandatory recording

Record what changed with the lightweight log command:

```bash
drift log --type screen|component|flow --id N [--outcome accepted|rejected|revised] "what changed and why"
```

It prints the delta ID — use it later with `record-outcome`. Include `--outcome` whenever the result is known; this builds pattern memory.

For structured deltas (what changed, from and to values), add `--target`, `--from`, `--to` (`--from`/`--to` need `--target`); the message is the reason:

```bash
drift log --type screen|component|flow --id N --target "element name" --from "previous value" --to "new value" "why this change"
```

If it warns "target was changed N times before", check whether this was already tried and failed.

Then take a screenshot (`drift screenshot --type screen --id N`, or `--variant-id N`; see CLI Reference and Screenshot options) and read it with the `Read` tool. Never report an iteration as done without seeing the actual output.

`drift log` and `drift screenshot` both end with a `lint:` line. If it isn't `lint: clean`, run `drift lint --file <f>` and fix `var-fallback` / `unregistered-param` / `no-raw-hex` / `local-root-token` / `inline-override` / `no-raw-motion` / `weights` (more than 2 font weights) / `banned-phrase` (lorem ipsum, click here, todo, fixme) issues before reporting done. If screenshot warns the server isn't running, start `drift serve` and recapture. A `file://` capture has no drift params.

`drift screenshot` also ends with an `inspect:` line. If it is not `inspect: clean`, run `drift inspect` (with the same target) and fix or justify each issue before reporting done.

---

## Feedback, hypothesis, focus, and re-orientation

**User gives feedback on a result** → record the outcome immediately (unless it came as a board verdict, already recorded; see below). Find the delta ID from `drift context --type T --id N` or the line `drift log` printed. Outcomes are the project's memory: `drift record-outcome --delta N --outcome accepted|rejected|revised`.

**Board verdicts** — on the Screens and Components boards the user can mark a variant Keep, Revise or Drop (with an optional one-line note) in its sheet. Each is saved as a `verdict` delta (Keep = accepted, Revise = revised, Drop = rejected) and shows in `drift context` as the variant's latest verdict (`● #12 v2.html  [v2]  — kept: "denser header works"`) and in WHAT WE'VE TRIED (`verdict  v2: kept — "note"`). The board also logs, as deltas, a variant the user chooses (`chosen  v2`), a status change (`status  exploring → approved`) and a needs-review toggle (`review  marked`). These are written by the board only; the CLI commands never log them. Read them in `drift context` before iterating and treat a board verdict exactly like user feedback: the outcome is already recorded, so do not `record-outcome` again. They are not listed under OPEN QUESTIONS. `drift tree --full` lists a variant's verdicts and status changes in Last changes, but not choices or needs-review toggles. Revise and Drop notes say what to change or avoid; act on them.

**Hypothesis, focus and usage context** — set them when first working on an item or when the user states a goal or how the screen is used:

```bash
drift screens set --id N --hypothesis "what we believe and want to test" --focus "which part of the design to focus on" --context "how and where it is used"
```

Hypothesis = what you're trying to prove. Focus = where to concentrate. Context = the situation of use (screens only), e.g. "one-handed, outdoors, glare"; viewport and device are screen types, not context. If either is missing and there are 2+ variants or changes, ask the user for them before continuing.

**Stuck or asked for next steps** → read the recent changes and outcomes in `drift context --type screen --id N`, then propose 1-3 focused next changes grounded in that history.

**Re-orienting after a gap** → `drift context --type screen|component|flow --id N` outputs current state, everything tried, and open questions (changes with no outcome). Use it instead of asking the user to recap.

---

## Approving and finalising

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

**Motion** — record easing/duration as params on a `motion` element, named `<name>-ease` / `<name>-duration`: `drift elements add --role motion --variant default`, `drift elements set --key motion/default --param card-ease --value "cubic-bezier(0.4, 0, 0.2, 1)"`, then `drift elements approve --scope global --key motion/default`. Designs use `var(--<name>-ease)` / `var(--<name>-duration)` in transitions and animations, never raw `cubic-bezier()` or ms/s values; lint flags them.

---

## Screen types

A screen type is a named viewport size (`desktop 1280x800`, `mobile 375x667`), not a variant: every screen variant has exactly one, and is designed for that size. New projects start with `desktop` 1280x800. While the project has one type, new screen variants get it; with more than one, pass `--screen-type NAME` to `drift add-variant --type screen` or `drift screens add --file`, or drift refuses. `drift screenshot` uses the type's width and height unless `--width`/`--height` are given. Renaming or resizing a type keeps its variants. `drift screen-type rm` refuses while variants use the type (move them with `drift screens set-variant-type`) and for the last type. Components have no screen type; a flow shows each step at every type (see Flows).

A screen should have a variant for every screen type, or be marked N/A for the types it does not need (a cart drawer that only exists on mobile is N/A for `desktop`). `drift screens set-na --id N --screen-type NAME` marks it; `drift screens clear-na` removes the mark. `set-na` refuses while the screen already has a variant of that type, and adding a variant of that type later clears the mark. The board shows an N/A lane instead of the dashed "missing" one, and `drift context --type screen --id N` prints a coverage line such as `coverage: phone missing, tablet N/A, desktop ✓`: add the missing variants or mark them N/A.

---

## CLI Reference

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

## Dashboard

```bash
drift serve          # prints its URL; `drift serve --status` shows it again
drift serve --stop
```

Nav order: **Elements → Components → Screens → Flows** — systems before screens.

- **Elements** page: one board, tiles grouped by kind; the pill filters them (all, drifted, proposed, unused). Click an element for its sheet: edit, add or remove values (typing repaints the tile and the previews), approve one value or all for this element, its role or globally, undo an approval, fork or delete it (⋯), see where it is used (each screen or component by name, with live previews of the files) and its value history. With nothing selected (`I`), the sheet shows the role and global defaults every element inherits and a form for a new element.
- **Components** page: one board, a lane per component with its variants as live frames (hover, press, type inside them). Click a caption for the variant's sheet, a lane or its name for the component's. Drag a caption to move that variant (the others are pushed aside; positions are saved); drag a lane to reorder components. Tidy (`T`) lines each lane up in one row, `⇧T` returns to creation order. The variant sheet's Styles section lists the elements that variant uses, with their params editable in place: typing repaints every frame, leaving the field saves. Values written straight into the file are not listed. Past 5 elements each group starts collapsed (click its name to open). Try in: one link per screen that uses the component, opening that screen's variant file that includes the component (the chosen one when it does) in a new tab with this variant swapped in (`/design/<file>?use=<variant file>`; nothing is saved). Below it: Differences from the chosen variant (each changed style, element by element), States (rest, hover, focus, pressed, disabled side by side, flagged "no style" when the file has none for a state) and Widths (the page at 320, 600 and 960 px). `B` cycles the frame background: the page as designed, light, dark, checkerboard. The Structure section's screens and components link to their boards.
- **Screens** page: one board per screen, a lane per screen type, frames at exactly the type's size. A variant's sheet (in order): Verdict, About, Styles, Differences, Selected per type, Decision log. Styles is the Components sheet's section, for the whole page: the elements it uses with their params editable in place (typing repaints every frame on the board that uses the element, leaving the field saves). Past 5 elements each element's group starts collapsed; click its name to open it (the Components sheet follows the same rule). Differences lists the changed styles, element by element, against the chosen variant of the same screen type; it is absent on the chosen variant itself and when the type has none chosen, and never compares across types. No States or Widths on screens. The screen's own sheet (click the board's name) shows About (description, hypothesis, focus, context, rationale), then Conditions: the open ones and the closed ones with their note, read-only; the header counts the open ones. Components and flows show Conditions the same way.
- **Verdict** (Screens and Components boards): a variant's sheet has Keep / Revise / Drop buttons; a click opens a one-line optional note (Enter or Save saves, Esc cancels). The latest verdict shows as a small mark on the frame caption and on the variant's row, and the Decision log lists it. Choosing a variant, changing status and toggling needs-review are logged there too; all of it reaches `drift context` (see Feedback).
- **Notes** (Screens, Components and Flows boards): the Info sheet has a Notes section: the thread of review and handoff notes, oldest first, with the board's own verdict notes mixed in read-only. Each note shows author, variant tag and kind; the check button resolves or reopens it. The input below saves on Enter; Review / Handoff picks the kind. A variant's sheet shows only that variant's notes, and a new note there is tagged with it. Approving or finalising from the board opens a small form (rationale, plus one condition per line; these are approval conditions, not notes, and block finalising until closed). Claude reads all of it in `drift context` (see OPEN NOTES / HANDOFF).
- **Flows** page: one board per flow, a lane per screen type (smallest first); each step shows its screen's chosen variant when it is of that type, else that type's first, else a "missing" box. A screen placed twice is two steps, the later marked "again". Steps sit in columns by the longest path of arrows to them; in a column the step with the most steps reachable after it takes the top row (the main path on top, side branches below), and a step stays level with the step before it where it can. A step with no arrow in or out of it sits in its own row at the bottom, in step order, set apart by a wider gap and tagged "no links" (when other steps do have arrows). The arrows are the page links (see Inter-screen navigation): in each lane, every `/screen/<id>` link in a step's file for that type is an arrow to that screen's step, labelled with the link text; a phone file can link differently from the desktop one, so lanes can differ. A link to a screen outside the flow hangs under the step ("off flow"). A step's sheet (click its caption) lists its arrows and off-flow links (Add as step), Play from here, Open screen; ⋯ moves or removes the step. `+ Step` adds a screen after the selected step (or last). `P` / Play opens the flow in a new tab: the real pages at the type's size, their `/screen/` links move along the arrows, a link to a screen outside the flow says "off flow", and the bar has the screen type, Back and Restart.
- Design file edits live-reload the page.

---

## Components — late extraction rule

Design happens at the screen level. Extract a component only when the same UI pattern is confirmed in 2+ approved or finalised screens; registering earlier fights the preview mechanics and yields fragments with no benefit. Component registrations are approved pattern records plus agent style reference, not speculative extractions.

The CLI enforces this: `drift components add --name "..."` is blocked if <2 approved/finalised screens; `--force` bypasses the guard. `drift tree` marks components used in fewer than 2 screens `⚠ speculative — not confirmed in 2+ screens`, `drift tree` names the screens each component is used in, and `drift context --type component --id N` prints the rule every pass.

## Component reuse (server-side include)

Screen variants can reference shared components instead of copy-pasting HTML/CSS/JS:

```html
<link rel="drift-component" href="compose.html">
```

The server inlines the referenced file at serve time (board frames, `drift screenshot`). Components can nest up to 10 levels deep. A missing file becomes an HTML comment. To try another variant of a component in a screen without writing any file, add `?use=FILE` to `/design/<host>.html` or `/screen/<id>` (repeatable, one file per component): every include of a sibling variant of FILE's component is read from FILE instead, at every include depth. The host must include some variant of that component; FILE must be a variant of exactly one component; otherwise the server answers 400 `{"error": ...}`. `?use` on a non-HTML file is a 400 too. `drift screenshot` / `drift inspect --use FILE` do the same (server required). Nothing is saved, no verdicts apply to swapped views. Use it only when reuse is confirmed (see late extraction rule). When writing new variants, check the components in `drift tree` and reference approved components instead of reimplementing.

## Inter-screen navigation

Link screens by ID with `/screen/<id>`. The server resolves it to the currently selected variant, so links survive file renames and follow variant selection.

```html
<a href="/screen/2">← Inbox</a>
<button onclick="location.href='/screen/5'">Review →</button>
```

`/screen/<id>?type=mobile` serves that screen type's variant instead (the chosen one when it is of that type, else the type's first). Requires the server running. 404 if no screen matches the ID or the screen has no variants (of that type).

Flows draw their arrows from these links. For each step and screen type, every `/screen/<id>` link in that step's file for that type (component includes counted) is an arrow, when `<id>` is a screen in the flow. When the screen is in the flow more than once, the link goes to its nearest later step after the from-step, else to its earliest step; a link to the step's own screen is never an arrow, even when that screen is in the flow twice. The arrow's label is the link text of the `<a>` (else its `aria-label`); several links to one screen in a file give the first label plus a count (`Checkout ×2`); a link outside an `<a>` (onclick, form action) has no label. Links to screens outside the flow are listed as off flow. To change a flow's arrows, change the links in the files; `drift context --type flow --id N` shows the result.

---

## Updating drift

`drift update` re-runs the installer (CLI, its dependencies, Chromium) and then reinstalls this skill. To update only the skill:

```bash
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/skill-install.sh | bash
```

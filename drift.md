# /drift — Design Exploration Session

Run through these steps in order on every invocation.

---

## Step 1 — Check drift CLI is installed

```bash
drift --help
```

- Works → skip to Step 2.
- `command not found` or any error → install automatically:

```bash
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash
source ~/.zshrc 2>/dev/null || source ~/.bashrc 2>/dev/null || true
```

Tell the user: "drift CLI installed. Continuing setup."

---

## Step 2 — Check project is initialized

```bash
drift screens list
```

- Works → skip to Step 3.
- Errors → initialize:

```bash
drift init
```

---

## Step 2.5 — Ensure server is running

```bash
curl -s http://localhost:7842/api/status > /dev/null 2>&1 && echo "running" || echo "stopped"
```

- `running` → skip.
- `stopped` → start in background:

```bash
drift serve &
sleep 1
```

Do not tell the user unless the server was just started. If started, say: "Dashboard running at http://localhost:7842"

---

## Step 3 — Orient with tree

```bash
drift tree
```

This gives a complete project overview in one shot. Use it to understand what exists before touching anything. Do not run `screens list` / `components list` / `flows list` separately — `drift tree` replaces all three.

Alternatively, `drift start` gives a focused session brief: needs-review, active hypotheses, open items, and recent accepted/rejected outcomes in one shot.

For the project-wide reuse briefing — preferred defaults, existing elements, existing components, open suggestions, rules, recent outcomes, in that order — run:

```bash
drift context
```

Add `--new-screen "<description>"` to rank existing components as reuse candidates before building something new.

If resuming after a gap or starting a new session with existing work, use `--full` instead:

```bash
drift tree --full
```

This adds rationale, all variants with their labels and rationale, and last 3 changes per item — everything needed to orient without running `drift context --type ... --id ...` per item.

Read `.drift/system.md` for approved decisions and global rules.

---

## Step 4 — Report to user

Brief summary based on `drift tree` output:
- Count by type and status (exploring / approved / finalised)
- Items flagged needs-review
- Items with 2+ variants ready for decision
- Items with no variants yet

Keep it short. User directs next steps.

---

## The element identity system (core mechanism)

drift's central idea: shared visual properties live in **element identities**, not in each HTML file.

Mark reusable elements in markup with `data-drift="role/variant"`:

```html
<button data-drift="button/primary">Save</button>
<button data-drift="button/danger">Delete</button>
```

The server auto-injects a generated `/drift/elements.css` into every served design file, containing one `[data-drift="role/variant"]{--param:value;...}` block per identity — you never link it manually. Design files consume the values via `var(--param)`:

```css
[data-drift="button/primary"] { border-radius: var(--radius); }
```

Changing a param on the identity ripples to every screen that uses it — no find-and-replace across files.

Never write a `var()` fallback (`var(--radius, 8px)`). A missing param must visibly break in the screenshot, not silently render a hardcoded value. `drift lint` flags every fallback (`var-fallback`). Fix it by setting the value on the element: `drift elements set --key role/variant --param radius --value 8px`. Params are defined only on `[data-drift]` elements and inherit to descendants, so page-level values (body background, base text color) need a tagged ancestor, e.g. `<body data-drift="surface/page">`.

`drift lint` also flags every `var(--x)` no drift source defines for the file (`unregistered-param`, one per name): x must be a param on one of the file's data-drift elements, or a role/global pref. Declaring `--x` in the file's own CSS doesn't count — register it with `drift elements set`. Files with no data-drift element get no drift params at all.

Lint names the data-drift key that governs each flagged var() when it can work it out: it matches the rule's selector against the file's markup, including markup strings in `<script>`. If no element governs the var, lint tells you to tag the element first. If it can't map the selector, it lists the file's keys. To see what every var() actually resolves to: `drift elements resolve --file f.html [--line N] [--var x] [--unresolved]`. Supported selectors: tag, `*`, `.class`, `#id`, `[attr]`/`[attr=v]`, compounds, descendant/`>`, `:root`. Other pseudos are ignored; `:not/:has/:is/:where`, `+`/`~` and nesting are not mapped. Classes that only JS adds (`.done`, `.open`) are ignored when matching. Elements created with `createElement` + `className` can't be mapped.

data-drift inside `<script>` is scanned too: markup strings (`innerHTML`, template literals), `setAttribute('data-drift', 'role/variant')`, `el.dataset.drift = 'role/variant'`. Interpolated keys (`${...}`) are ignored — write literal keys, and a `data-drift="..."` written inside a `//` line comment is scanned as if live. After upgrading drift, run `drift scan --force` once so cached files are rescanned.

```bash
drift scan                                          # (re)discover data-drift identities in .drift/design/ — runs automatically on server start and after add-variant
drift elements list
drift elements show --key button/primary            # current vs preferred params, usage
drift elements set --key button/primary --param radius --value 8px
drift elements approve --key button/primary --param radius --scope element|role|global
drift elements fork --from button/primary --variant danger --reason "destructive action needs its own color"
drift elements usage --key button/primary
drift elements resolve --file f.html                # governing data-drift key + resolved value for every var() in the file
```

**Approving is deliberate.** `set` changes the live value; it does not become a "preferred default" until `approve`. Preferred values resolve element → role → global — `elements show` flags when an element's current value has drifted from its resolved preference. Undo with `elements unset` (live value) / `elements unapprove` (preferred default) — never raw SQL.

**Per-instance override → fork, don't hardcode.** An inline `style="--radius:0"` beats the CSS attribute selector and works, but `drift lint` flags it as a divergence and suggests forking a new identity instead — that keeps the override discoverable and reusable instead of a silent one-off.

---

## Before every design iteration — mandatory pre-flight

Before touching any HTML file, run:

```bash
drift context --type screen|component|flow --id N
```

Then **respond to the output before generating anything**:

1. **State constraints** — list which patterns from hypothesis, focus, global rules, and recent changes apply to this iteration. Be explicit: "The hypothesis is X. The focus is Y. These recent rejections apply: Z."
2. **State the test** — what specific thing is this iteration testing or exploring?
3. **Only then** write or modify HTML.

This is not optional. Context is the input. Generation without grounding is drift (the failure mode this tool is named after).

If the context ends with `--- GENERATE AGAINST THIS ---`, that is a hard stop — respond to it before proceeding.

Also check for approved components and element identities to reuse:

```bash
drift components list
drift elements list
```

Never reimplement a component or a visual pattern that already exists as approved.

**First iteration rule:** If no HTML file exists yet for this item — skip context, write the HTML first, then run context on the next pass.

---

## After every design iteration — mandatory recording

After writing or modifying an HTML file, record what changed using the lightweight log command:

```bash
drift log --type screen|component|flow --id N [--outcome accepted|rejected|revised] "what changed and why"
```

One line, one string. Prints the delta ID it created — use that ID later with `record-outcome`.

Include `--outcome` whenever the result is known — this builds the project's pattern memory and feeds `drift audit`'s rule-promotion detection.

For structured delta recording (when you need from/to values or specific change types):

```bash
drift screens change --id N \
  --type layout|copy|color|spacing|interaction|other \
  --target "element name" \
  --from "previous value" \
  --to "new value" \
  --reason "why this change"
```

If the command warns "target was changed N times before", check if this has already been tried and failed before proceeding.

Then take a screenshot and read it:

```bash
drift screenshot --type screen --id N
drift screenshot --variant-id N          # capture a specific variant directly (--type only if N exists in 2+ types)
```

Read the screenshot with the `Read` tool. Never report an iteration as done without seeing the actual output.

`drift log` and `drift screenshot` both end with a `lint:` line for the file. If it isn't `lint: clean`, run `drift lint --file <f>` and fix `var-fallback` / `unregistered-param` / `no-raw-hex` / `local-root-token` issues before reporting the iteration done. If screenshot warns the server isn't running, start `drift serve` and recapture. A `file://` capture has no drift params.

---

## When user gives feedback on a result

Record the outcome immediately:

```bash
drift screens record-outcome --delta-id N --outcome "what happened"
```

Find the delta ID from `drift context` output, `drift explain`, or the line `drift log` just printed. Outcomes are the memory of the project — always record them.

---

## Setting hypothesis and focus

When starting work on an item for the first time, or when the user states a goal:

```bash
drift screens set-hypothesis --id N --hypothesis "what we believe and want to test"
drift screens set-focus --id N --area "which part of the design to focus on"
```

Hypothesis = what you're trying to prove. Focus = where Claude should concentrate — prevents drift into unrelated areas.

If hypothesis or focus are missing and there are 2+ variants or changes, ask the user to provide them before continuing.

---

## When stuck or asked for next steps

```bash
drift context --type screen --id N
```

Read the recent changes and outcomes in the output, then propose 1-3 focused next changes grounded in that history rather than inventing next steps from scratch.

---

## Re-orientation after a gap

If resuming work after a break or the context feels unclear:

```bash
drift explain --type screen|component|flow --id N
```

This outputs: current state, what's been tried, open questions (changes with no outcome recorded). Use it instead of asking the user to recap.

---

## Approving and finalising

**Approving** — user selects a variant:

```bash
drift screens select-variant --variant-id N          # by ID
drift screens select-variant --id N --file "f.html"  # by filename (when ID unknown)
drift screens set-rationale --id N --rationale "why this variant won"
drift screens set-status --id N --status approved
drift sync-system
```

Rationale is mandatory before `set-status approved`. If missing, ask the user first. `select-variant` carries the chosen variant's own rationale onto the parent automatically when the parent has none yet — pass `--rationale` on `select-variant` to override.

**Finalising** — locked, no further changes:

```bash
drift checklist show --type screen --id N            # empty / overflow / error / loading states
drift checklist set --type screen --id N --item empty --status done|na
drift screens set-status --id N --status finalised    # blocked until every checklist item is done or na
drift screens set-status --id N --status finalised --force  # escape hatch; prints what was skipped
drift sync-system
```

Rationale must already exist.

**After any batch of approvals** → always `sync-system`.

---

## Needs-review handoff

When a design needs human judgment before continuing:

```bash
drift screens needs-review --id N
```

The dashboard highlights it. Clear it when resolved:

```bash
drift screens clear-needs-review --id N
```

---

## UI Verification (mandatory)

After ANY change to the `drift/server/` or `drift/ui/` code (CSS, JS, HTML):

1. Start server: `drift serve`
2. Take a browser screenshot of `http://localhost:7842`
3. Navigate to the affected section, verify visually
4. Only report done after screenshot confirms it looks correct

Never report a UI fix as done without a screenshot.

---

## CLI Reference

```bash
# Orientation
drift start                    # session brief: needs-review, hypotheses, open items, recent outcomes
drift tree
drift tree --full              # full context: rationale, all variants, last 3 changes per item
drift context                                                # project-wide reuse briefing
drift context --new-screen "<description>"                   # + ranked component reuse candidates
drift context --type screen|component|flow --id N            # per-entity context (pre-flight)
drift explain --type screen|component|flow --id N

# Screens / Components / Flows (same surface on all three, plus a few type-specific commands)
drift screens list
drift screens add --name "..." [--description "..."] [--usage "..."]
drift screens show --id N
drift screens set-status --id N --status exploring|approved|finalised [--force]
drift screens set-rationale --id N --rationale "..."
drift screens set-description --id N --description "..."
drift screens rename --id N --name "..."
drift screens delete --id N
drift screens set-parent --id N --parent N              # screens only
drift components link --id N --screen N                 # components/flows only
drift components unlink --id N --screen N                # components/flows only
drift screens select-variant --variant-id N
drift screens select-variant --id N --file "filename.html" [--rationale "..."]
drift screens remove-variant --variant-id N
drift screens move-variant --variant-id N --to N
drift screens set-hypothesis --id N --hypothesis "..."
drift screens set-focus --id N --area "..."
drift screens needs-review --id N
drift screens clear-needs-review --id N
drift screens change --id N --type T --target "..." --from "..." --to "..." [--reason "..."]
drift screens record-outcome --delta-id N --outcome "..."
drift screens set-variant-rationale --variant-id N --rationale "..."
drift screens flag-variant --variant-id N [--reason "..."]
drift screens unflag-variant --variant-id N
# (same command surface for `components` and `flows`; components also take --force on `add`)

# Element identities (data-drift="role/variant")
drift scan [--force]
drift elements list
drift elements show --key role/variant
drift elements add --role R --variant V
drift elements set --key role/variant --param P --value V
drift elements unset --key role/variant --param P
drift elements approve --key role/variant [--param P] [--scope element|role|global]
drift elements unapprove --param P --scope element|role|global [--key role/variant]
# --scope role also accepts a bare role for --key (e.g. --key button), not just role/variant
drift elements fork --from role/variant --variant V --reason "..."
drift elements usage --key role/variant
drift elements resolve --file f.html [--line N] [--var x] [--unresolved]
# --var takes the bare name ("radius"); for the dashed form use --var=--radius
# (argparse treats a bare "--radius" after --var as another flag, not its value)
drift elements delete --id N

# Quality gates
drift lint [--file f.html]          # also auto-summarized by log/screenshot
drift audit                          # near-duplicate markup + rule-promotion candidates -> suggestions
drift suggestions list
drift suggestions dismiss --id N
drift rules list
drift rules promote --suggestion-id N
drift check contrast [--pair fg:bg]
drift check impl
drift link-impl --id N --path <shipped-file>
drift checklist show --type screen|component|flow --id N
drift checklist set --type screen|component|flow --id N --item empty|overflow|error|loading --status pending|done|na

# Colors
drift colors combos [--near "#hex"] [--limit N]
drift colors near "#hex"
drift colors show N

# Logging (lightweight, preferred over screens change)
drift log --type screen|component|flow --id N [--outcome accepted|rejected|revised] "what changed and why"
drift log --type screen|component|flow --id N --variant-id N [--outcome ...] "what changed and why"

# Shared
drift add-variant --type screen|component|flow --id N --file "file.html" [--label "..."] [--rationale "..."]
drift add-variant --type screen|component|flow --id N --from-variant-id N [--label "..."]   # copy an existing variant's file
# Note: --file accepts absolute paths — drift copies the file into .drift/design/ automatically
drift screenshot --type screen|component|flow --id N [--width 1280] [--height 800]
drift screenshot --variant-id N                                                      # capture a specific variant directly (--type only if N exists in 2+ types)
drift screenshot --type screen --id N --class ".selector:classname"                  # add class before capture (repeatable)
drift screenshot --type screen --id N --js "document.querySelector(...).classList.add('expanded')"
drift screenshot --route elements                  # capture a dashboard page (server must be running)
drift screenshot --route "#/element?key=button/primary"
drift sync-system
drift serve [--port N]
drift serve --stop
drift serve --restart
drift update

# Every command above also accepts a global --json flag for machine-readable output.
```

---

## Iteration loop (summary)

Every design pass follows this exact sequence — no shortcuts:

```
drift context           → read output fully
[state constraints]     → which patterns apply, what is being tested
[write / edit HTML]     → generate FROM context, not from scratch
drift screenshot        → see actual output + lint line; fix lint before done
drift log --outcome     → record what changed, why, and outcome (accepted/rejected/revised)
[user gives feedback]
drift record-outcome    → capture the result (only if using screens change)
```

The step between `drift context` and writing HTML is not optional. If you cannot state the constraints and the test, run `drift explain` first.

If stuck: re-read `drift context` output and propose grounded next steps.
If re-orienting: `drift explain` → resume from ground truth.

---

## Screenshot dynamic states

To capture a UI state without editing the HTML file, use `--class` or `--js`. Both require the drift server to be running.

**`--class SELECTOR:CLASSNAME`** — adds a class to an element before capture. Repeatable.

```bash
drift screenshot --type screen --id 1 \
  --class ".list-pane:select-mode" \
  --class ".bulk-bar:active"
```

**`--js JS`** — executes arbitrary JS in the page before capture.

```bash
drift screenshot --type screen --id 1 \
  --js "document.querySelector('#headerControls').style.display='none'"
```

Both flags can be combined. The HTML file is never touched — classes and JS are injected server-side at capture time only.

### Capturing a dashboard route

`--route` captures a dashboard page instead of a design file — the elements list, an element detail page, anything behind a `#/...` hash route:

```bash
drift screenshot --route elements                  # capture a dashboard page (server must be running)
drift screenshot --route "#/element?key=button/primary"
```

Dashboard captures load `/?capture=1#/<route>`: the `capture` flag turns off the dashboard's SSE live-reload connection. Headless Chrome's `--virtual-time-budget` pauses while any fetch is pending, and SSE never finishes, so without the flag Chrome writes no file and is killed at the timeout. Plain `--screenshot` without the budget fires at the load event, before the view's API fetch lands, so you get an empty page. Design-file captures don't open SSE and aren't affected.

`--route` is project-scoped: the running server remembers which project directory it's serving, and `--route` refuses to run against a server started for a different project (clear error naming both projects), rather than silently capturing someone else's dashboard. `--element`/`--js`/`--class` and `drift compare` get the same check, since they also depend on the live server. Plain `drift screenshot` (no `--route`/`--element`/`--js`/`--class`) is more lenient: a server running for a different project is treated the same as no server at all — it falls back to the `file://` capture path (with the usual "drift params unresolved" warning) instead of erroring, since that path never needed the server's project to match in the first place. A server started before this check existed has no recorded project; `--route`/`--element`/`--js`/`--class`/`compare` ask you to `drift serve --restart` it, and plain `drift screenshot` falls back to `file://` the same as a mismatch.

---

## Dashboard

```bash
drift serve          # starts at http://localhost:7842
drift serve --stop
```

Nav order: **Elements → Components → Screens → Flows** — systems before screens, per the tool's own design philosophy.

- **Elements** page: current params editable inline, resolved preferred defaults shown alongside, a live grid of every screen using that identity. Typing updates the preview iframes instantly (no network round-trip); committing sends one `PATCH`.
- **Compare**: click any card to add it to the compare bar (up to 4), then open `#/compare` — a dedicated full page, not a modal.
- Live reload over SSE: design file edits reload the page; an element param write swaps just the `elements.css` link (no full reload, scroll position kept).

---

## Components — late extraction rule

**Components are extracted late, not upfront.**

Design happens at the screen level. Extract a component only when the same UI pattern is confirmed in 2+ approved or finalised screens. Registering a component speculatively (before that confirmation) fights the preview mechanics and produces fragments with no real benefit.

The drift CLI enforces this:

```bash
drift components add --name "..."          # blocked if <2 approved/finalised screens
drift components add --name "..." --force  # bypass guard when you know what you're doing
```

`drift tree` flags components with fewer than 2 linked screens as `[speculative]`.
`drift components list` shows a reuse count on each component.
`drift context --type component --id N` prints the rule as a reminder every pass.

**drift component registrations = approved pattern records + agent style reference**, not speculative extractions.

---

## Component reuse (server-side include)

Screen variants can reference shared components instead of copy-pasting HTML/CSS/JS. Add to any screen HTML file:

```html
<link rel="drift-component" href="compose.html">
```

The drift server inlines the referenced file at serve time — works in the preview drawer, compare page, and `drift screenshot`. Components can reference other components (up to 10 levels deep). If the file is not found, an HTML comment is injected in its place.

Only use `<link rel="drift-component">` when reuse is confirmed (same UI in 2+ finalised screens) — not speculatively.

When writing new screen variants, always check if approved components exist (`drift components list`) — reference them via `<link rel="drift-component">` instead of reimplementing.

---

## Inter-screen navigation

Screen HTML files can link to other screens by ID using the `/screen/<id>` route.

The server resolves the ID to whichever variant is currently selected, so links survive file renames and automatically follow variant selection.

```html
<a href="/screen/2">← Inbox</a>
<button onclick="location.href='/screen/5'">Review →</button>
<a href="/screen/3" style="text-decoration:none">Open thread</a>
```

Requires the drift server to be running. Falls back to a 404 if no screen matches the ID or the screen has no variants.

---

## Updating drift

```bash
drift update
```

To update this skill:

```bash
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/skill-install.sh | bash
```

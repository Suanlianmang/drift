---
name: drift
description: Design exploration with the drift CLI — screens, variants, components, element identities (data-drift), flows, screenshots, approvals. Use when the project has a .drift/ directory, when the user runs /drift, or when designing, iterating on, reviewing or approving HTML screens or components in a drift project. Holds the mandatory iteration loop (context → constraints → write → log → screenshot → lint/inspect).
---

# drift — design exploration

drift tracks design exploration as screens, components and flows, each with variants (HTML files), outcomes and approvals. Use it so every iteration is grounded in what was already tried.

## Setup

Run these in order at the start of a session.

1. Run `drift --help`. If it fails, try `~/.drift/bin/drift --help` (use that path if it works). If that fails too, ASK the user before installing. Show: `curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash`. Say it needs uv, writes `~/.drift`, and adds a PATH line to the shell rc. Run it only on a yes.
2. Run `drift tree`. If it errors, run `drift init`.
3. Run `drift serve --status`. Exit 0 prints the dashboard URL: running, say nothing. Exit 1 (`not running`, or `starting, retry`): run `drift serve & sleep 1`, then `drift serve --status` and tell the user "Dashboard running at <the URL it prints>".

## Orient and report

- `drift tree` is the one-shot overview; use it before touching anything.
- `drift tree --full` after a gap: adds rationale, all variants, last 3 changes per item.
- `drift context` (no args): project-wide reuse briefing (preferred defaults, elements, components, recent outcomes) plus board actions and hand-set params since the last project-wide run.
- Read `.drift/system.md` for global rules.

Then report briefly: counts by type and status (exploring / approved / finalised); items flagged needs-review; approved items with open conditions; items with 2+ variants ready for decision; items with no variants yet. The user directs next steps.

## The loop (every iteration, in order)

1. **Context.** Run `drift context --type screen|component|flow --id N`. Read `SINCE LAST CONTEXT` first (board verdicts, choices, status changes, new or resolved notes, files `edited outside drift`, element params the user set), then `OPEN NOTES` and `HANDOFF`. Act on each Revise or Drop note and open note, then `drift note resolve --id N`. Never undo a hand edit: reread the file first. If output ends with `--- GENERATE AGAINST THIS ---`, that is a hard stop: respond to it before anything else. Skip this step only on the first iteration, when no file exists yet.
2. **State constraints and the test**, explicitly: "The hypothesis is X. The focus is Y. It is used Z. Still open: W. These recent rejections apply: V. This iteration tests T." `CONTEXT:` is how and where the screen is used: design for it. `OPEN CONDITIONS` are what the approval does not cover: work on them, do not undo what was approved. If hypothesis or focus is missing and there are 2+ variants, ask the user, then `drift screens set --id N --hypothesis "..." --focus "..." --context "..."`.
3. **Write the HTML.** Tag reusable elements `data-drift="role/variant"` and read values with `var(--param)`. Reuse approved components with `<link rel="drift-component" href="x.html">` instead of reimplementing them. Link screens with `/screen/<id>`. Never link `/drift/elements.css`; the server injects it.
4. **Log.** `drift log --type T --id N [--outcome accepted|rejected|revised] "what changed and why"`. It prints a delta id. Add `--target/--from/--to` for structured changes. A warning "target was changed N times before" means check whether it was already tried and failed.
5. **Screenshot.** `drift screenshot --type screen --id N` (or `--variant-id N`), then read the image with the `Read` tool.
6. **Lint and inspect.** `drift log` and `drift screenshot` end with a `lint:` line, and screenshot with an `inspect:` line. Anything but `clean`: run `drift lint --file <f>` / `drift inspect` (same target), fix or justify each issue before reporting done.
7. **User feedback.** Record it at once: `drift record-outcome --delta N --outcome accepted|rejected|revised`. Exception: a board verdict (Keep / Revise / Drop) is already recorded; read it in `drift context` and act on it, do not record again.

Stuck or asked for next steps: read recent changes and outcomes in `drift context`, then propose 1-3 focused changes grounded in that history. After a gap, use `drift context` instead of asking for a recap.

## Hard rules

- No `var()` fallback (`var(--radius, 8px)`): a missing param must visibly break in the screenshot.
- Register params on `[data-drift]` elements (`drift elements set --key role/variant --param P --value V`), never in the file's own CSS: only registered params ripple to every screen.
- Per-instance override: fork the identity (`drift elements fork`), do not hardcode inline: forks stay discoverable and reusable.
- Approve deliberately: `elements set` changes the live value; only `elements approve` makes a preferred default. Undo with `unset` / `unapprove`, never raw SQL: SQL skips drift's checks and history.
- A rationale is required before `--status approved`; ask the user if missing. Never write conditions into the rationale: conditions block finalising, prose does not.
- Finalised is locked: no new variants, selections, edits, logs or flow edits until the status goes back. Open conditions block finalising; resolve or waive each.
- Extract a component only when the pattern is confirmed in 2+ approved screens: earlier extraction yields fragments with no benefit.
- Never undo the user's hand edits: they are decisions.
- Never report an iteration done without having seen its screenshot.
- Motion (easing, duration) lives in params on a `motion` element, never raw `cubic-bezier()` or ms values: lint flags them.
- Ask before installing or updating drift (`drift update`): both write outside the project.

## Lifecycle commands

```bash
drift screens add --name "..." [--file f.html [--screen-type NAME]]   # same for components; flows: drift flows add
drift add-variant --type screen|component --id N --file f.html [--label "..."] [--screen-type NAME]
drift screens select-variant --variant-id N            # user picks a variant
drift screens set --id N --rationale "why" --status approved [--condition "desktop only"]...
drift screens resolve-condition --condition-id N [--waive] --note "..."
drift screens set --id N --status finalised            # locks; refused while a condition is open
drift screens needs-review --id N                      # human judgment needed; clear-needs-review when resolved
drift note add --type T --id N [--variant VID] [--handoff] "text"
drift screens set-na --id N --screen-type NAME         # N/A for a screen type; clear-na undoes it
```

A screen needs a variant for every screen type (named viewport sizes, e.g. `desktop 1280x800`) or an N/A mark. With 2+ types, pass `--screen-type`. Before finalising, check empty, overflow, error and loading states. The same surface exists for `components`; flows have no variants (steps via `drift flows add-step`).

## Reference (read when needed)

- `references/cli.md`: exact flags, `--json` shapes, screen types, screenshot options, updating, and the exact semantics of context/SINCE, notes, outcomes, approval, conditions and finalising.
- `references/elements.md`: element identities, lint findings, element params, motion.
- `references/composition.md`: component includes, `?use`, `/screen/<id>` links, flow arrows, late extraction.
- `references/board.md`: only when the user talks about the board, or you capture a `--route`.

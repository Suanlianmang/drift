# Changelog

## 0.1.1 — 2026-12-13

Flow board fixes for large flows.

### Fixed
- The zoom pill and help button no longer slide off screen on wide boards. The board was a hidden scroll container that the browser could scroll sideways; it now clips instead.
- Highlighting a step's arrows no longer makes the whole graph flicker: faded arrows change stroke colour instead of animating opacity on every arrow.

### Changed
- Flow arrows that share an end are bundled: they share one track out of a step and one way into a step, and draw as one line until they part. Arrows into one step with the same text carry one label (224 labels down to about 15 on a 25-step flow with a shared sidebar).
- Hovering lights a step's or arrow's arrows only after the pointer rests about 650 ms, and keeps them lit for about 300 ms after it leaves, so passing over the board does not flash.
- Boards zoom out to 2% (was 5%).

## 0.1.0 — 2026-12-13

First tagged release. drift is a terminal tool and local dashboard for tracking design exploration alongside Claude Code: screens, components and flows, each with HTML variants, moving through exploring → approved → finalised, with every decision recorded where Claude can read it.

### Install

```sh
curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash
```

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/). Installs the CLI into `~/.drift/` and, when Claude Code's config directory exists, the matching `/drift` skill. Check with `drift --version`; update with `drift update`.

### What's in it

**Tracking and memory**
- Screens, components and flows, with variants as HTML files, a chosen variant, rationale, hypothesis, focus and usage context.
- `drift log` / `drift record-outcome`: every change and its outcome, so later passes know what was tried and what failed.
- `drift context`: a per-item briefing (state, everything tried, open questions) with a `SINCE LAST CONTEXT` block listing board actions, hand edits, new variants and notes since the previous read; project-wide reuse briefing without arguments.
- Approval with conditions (`--condition`, `resolve-condition`); open conditions block finalising. Finalised items are locked.
- Review and handoff notes per item or variant, from the board or `drift note`.

**Element identities**
- `data-drift="role/variant"` elements carry shared params; the server injects a generated `elements.css` into every design file, so one change ripples to every screen.
- Preferred defaults by element, role or global scope; fork instead of inline overrides.
- `drift lint`: var() fallbacks, unregistered params, raw hex, raw motion, inline overrides, font-weight sprawl, banned phrases. Selector matching runs in a real browser.

**Seeing the result**
- `drift screenshot` (Playwright Chromium): screen-type sizes, `--class` / `--js` states, `--element` crops, dashboard routes.
- `drift inspect`: the rendered page as numbers — computed styles, overflow, clipped text, overlap, tap targets, contrast, console errors, failed requests.
- `?use=FILE` / `--use FILE`: render a screen with another variant of an included component, without writing any file.

**Composition**
- Component includes (`<link rel="drift-component">`), nested up to 10 levels; late-extraction guard (2+ approved screens).
- `/screen/<id>` links that follow the chosen variant; flows draw their arrows from those links.
- Project-wide screen types (named viewport sizes) with per-screen coverage and N/A marks.

**Dashboard** (`drift serve`, per project, live reload)
- Elements, Components, Screens and Flows boards: live frames, drag and tidy, side sheets with styles editable in place, differences, states and widths.
- Keep / Revise / Drop verdicts, choices and status changes reach Claude through `drift context`.
- Flow boards laid out from the real links, with play mode.
- Keyboard shortcuts with hints throughout; phone layout.

**Claude Code integration**
- `/drift` ships as a packaged skill (`SKILL.md` + references) installed by `drift skill install`, version-matched to the CLI and honouring `CLAUDE_CONFIG_DIR`. It holds the iteration loop: context → constraints and test → write → log → screenshot → fix lint/inspect.
- The skill asks before installing anything.

### Notes
- drift is a full rewrite of the tool formerly named "folio"; there is no migration from old `.folio/` data. The `folio-final` tag marks the last folio state.
- Project databases upgrade automatically (with a backup) when a newer drift opens them.

# drift — todo

## Now
- [x] Help card: keys and mouse sections, aligned columns (#41)

## Next: tab-by-tab pass (same as Screens got)
Hints, alignment, missing pieces on list board and detail page.
- [x] Components (shares board code with Screens, so most fixes carry over) — sheet Used in
- [x] Flows — help wording, status text, variant rows match the screen sheet
- [x] Elements — help wording

## Open decisions
- [ ] Two ⓘ icons on a board: top-bar Info (board details, `I`) and frame-caption Details (that variant). Now distinct jobs; decide whether the frame one stays, gets its own icon, or goes
- [ ] Phone: top-bar Info / `I` still shows the selected variant (phone sheet is selection-first); align with desktop or keep
- [ ] Elements list tile: "other" kind preview prints the params, and the meta line repeats them; drop one
- [ ] Element sheet: params shown twice (sample block above the inputs) for "other" kind
- [ ] Flow tile with no file of its own shows "no variant"; show the first step instead?

## Planned features (each needs a design talk first)
- [ ] Constraint spec per screen: target viewport, device, context
- [ ] Approval with conditions ("desktop only, mobile TBD")
- [ ] Review note thread per design
- [ ] Responsive previews at several sizes
- [ ] Handoff notes on approved designs
- [ ] Playwright MCP so Claude can inspect the served UI itself

## Housekeeping
- [ ] Stray old server on port 7842 against `/tmp/drift-dev`, not tracked by `drift serve --stop`; still on old code
- [ ] `CLAUDE.md` is gitignored, so the hints convention and test count live on this machine only; decide whether to track it

## Done (this round)
- [x] Components and Elements: one board each, no detail page; live component frames; elements edited in place
- [x] Component tiles and board frames take their content's size
- [x] Unified hover hints with shortcut key chips (#35)
- [x] Top-bar Info / `I` always shows board details; frame ⓘ shows the variant (#36)
- [x] Tile `…` button centered (#37)
- [x] `Cache-Control: no-cache` for UI, screenshots, design files (#38)
- [x] Drag to reorder tiles on list boards, order saved (#39)
- [x] `-` `=` zoom, `[` `]` prev/next board, `?` help; help card grouped, `⇧T` style (#40)

# Composition: components, includes, links, flows

Read when extracting a component, reusing one in a screen, linking screens, or editing a flow's arrows.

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

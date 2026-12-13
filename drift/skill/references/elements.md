# Element identities, lint and motion

Full detail of the element identity system. Read when tagging elements, setting params, or fixing a lint finding.

## The element identity system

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


## Lint findings

`drift log` and `drift screenshot` both end with a `lint:` line. If it isn't `lint: clean`, run `drift lint --file <f>` and fix `var-fallback` / `unregistered-param` / `no-raw-hex` / `local-root-token` / `inline-override` / `no-raw-motion` / `weights` (more than 2 font weights) / `banned-phrase` (lorem ipsum, click here, todo, fixme) issues before reporting done. If screenshot warns the server isn't running, start `drift serve` and recapture. A `file://` capture has no drift params.

**Motion** — record easing/duration as params on a `motion` element, named `<name>-ease` / `<name>-duration`: `drift elements add --role motion --variant default`, `drift elements set --key motion/default --param card-ease --value "cubic-bezier(0.4, 0, 0.2, 1)"`, then `drift elements approve --scope global --key motion/default`. Designs use `var(--<name>-ease)` / `var(--<name>-duration)` in transitions and animations, never raw `cubic-bezier()` or ms/s values; lint flags them.

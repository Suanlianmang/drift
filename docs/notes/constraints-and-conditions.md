# Design note: screen constraints + approval with conditions

Status: proposal (no code yet). **Stale since the rewrite:** the file/line refs below point at the old code.
Changed since: the DB has migrations (`drift/db/migrate.py`, `drift/db/migrations/`); there is no
`sync-system` and drift writes no `DECISIONS`/`PENDING` blocks into `system.md`, so constraints would reach
Claude through `drift context` / `drift tree` only; `set-status approved` now requires a rationale and
`finalised` locks the item. Re-check §0 before building from this. Covers two CLAUDE.md "Planned Features → Collaboration / Context" items:

1. **Constraint spec per screen** — target viewport, device, context attached to a screen.
2. **Approval with conditions** — approve, but attach conditions ("desktop only, mobile TBD").

Both feed the core problem (Claude generating blind): constraints and open conditions must reach
`drift context` and `system.md`, which is what Claude reads before generating (drift.md:84, :144-160).

---

## 0. Ground truth (what exists today)

- Schema is one file applied with `executescript` at `drift init` only: `drift/db/__init__.py:69-80`,
  called from `_cmd_init` (`drift/cli/cmd_top.py:128`) and `serve --create-db` when the DB is
  missing (`cmd_top.py:401-402`). Every table is `CREATE TABLE IF NOT EXISTS`. No `user_version`,
  no `ALTER`, no migration code; `schema.sql:2` says "No migrations". `db/elements.py:184-187`
  already hit this wall ("no migration path to widen a CHECK constraint").
- There is **no `drift approve` command for entities.** Approval is
  `drift screens set-status --id N --status approved` (`cmd_entities.py:89-92`, `:203-217`;
  drift.md:262-290). `elements approve/unapprove` (`cmd_elements.py:45-50`) is a different concept
  (param preferences) and is out of scope.
- "Unapprove" for an entity = `set-status --status exploring`. Finalise is gated by the checklist
  (`cmd_entities.py:204-210`), bypassed with `--force`.
- Per-entity tables not tied to one entity type use `entity_type`+`entity_id` with no FK
  (`deltas` `schema.sql:122-136`, `checklist_items` `:247-256`); screen-only tables use a real FK
  with `ON DELETE CASCADE` (`impl_links` `:258-265`). FKs are enforced (`db/__init__.py:52`).
- Derived entity fields come from `_attach_extras` (`db/entities.py:103-113`); `show`, `tree`,
  `context`, `sync-system`, `GET /api/<type>/:id` (`server/api.py:148-154`) all read through it.
- `system.md` is written by `_cmd_sync_system` (`cmd_top.py:182-216`): rewrites only the
  `DECISIONS` block (required, `:201`) and the `PENDING` block (optional, `:205`). The template is
  copied once and never re-copied (`db/__init__.py:85-88`), so existing projects keep old markers.

---

## 1. Schema (drift/db)

**Chosen:** two new tables, additive only, appended to `drift/data/schema.sql`.

```sql
-- Constraint spec per screen: one row per target device (desktop + mobile = 2 rows).
CREATE TABLE IF NOT EXISTS screen_constraints (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id  INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    device     TEXT NOT NULL,                                   -- lowercased label: desktop, mobile, kiosk...
    width      INTEGER CHECK(width IS NULL OR width > 0),       -- CSS px
    height     INTEGER CHECK(height IS NULL OR height > 0),
    context    TEXT,                                            -- "one-handed, outdoors, glare"
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now')),
    UNIQUE(screen_id, device)
);

-- Conditions attached at approval time. Generic over entity type (approval exists on all three).
CREATE TABLE IF NOT EXISTS approval_conditions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL CHECK(entity_type IN ('screen','component','flow')),
    entity_id   INTEGER NOT NULL,
    text        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','waived')),
    resolution  TEXT,
    created_at  TEXT DEFAULT (datetime('now')),
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_approval_conditions_entity ON approval_conditions(entity_type, entity_id);
```

Notes:
- `waived` is in the CHECK from day one: widening a CHECK later is impossible (`db/elements.py:184-187`).
  "mobile TBD → decided mobile is out of scope" is a real outcome, distinct from "fixed".
- Writes pass `clock.now()` for `created_at`/`updated_at`/`resolved_at` explicitly, like
  `db/quality.py:181` — the SQL defaults are only a fallback, so tests can pin time.
- `approval_conditions` has no FK (mixed entity types), so `delete_entity` (`db/entities.py:215-226`)
  must also `DELETE FROM approval_conditions WHERE entity_type=? AND entity_id=?` on the same
  connection. (`checklist_items` currently leaks orphans this way; not fixed here.)

**Ownership:** new module `drift/db/conditions.py` owns all SQL for both tables (one domain:
"what the approval is scoped to"). Public API:

```python
# screen constraints
set_constraint(screen_id: int, device: str, width: int | None = None, height: int | None = None,
               context: str | None = None, db_path=None) -> dict            # upsert on (screen_id, device)
clear_constraints(screen_id: int, device: str | None = None, db_path=None) -> int   # rows removed; None = all
list_constraints(screen_id: int, db_path=None) -> list[dict]                 # ORDER BY width DESC NULLS LAST, device
# approval conditions
add_conditions(entity_type: str, entity_id: int, texts: list[str], db_path=None) -> list[dict]
resolve_condition(condition_id: int, status: str, resolution: str | None = None, db_path=None) -> dict | None
                                                                             # status in {'resolved','waived'}
delete_condition(condition_id: int, db_path=None) -> bool                    # typo fix, not a resolution
list_conditions(entity_type: str, entity_id: int, open_only: bool = False, db_path=None) -> list[dict]
# connection-scoped helpers used by entities._attach_extras (same shape as its _fetch_* helpers)
fetch_constraints(conn, screen_id: int) -> list[dict]
fetch_conditions(conn, entity_type: str, entity_id: int) -> list[dict]
```

`device` is normalised `strip().lower()` inside `set_constraint`/`clear_constraints`; empty → `ValueError`.
`_attach_extras` adds `entity["conditions"]` for all types and `entity["constraints"]` for screens.
Cost: +1–2 indexed queries per entity on an already N+1 path (`db/entities.py:122-123`); at drift scale
(tens of entities, local SQLite) this is microseconds. Batch later only if `list_entities` shows up hot.

**Migration — chosen:** add `ensure_schema(db_path=None) -> None` in `drift/db/__init__.py`: runs
`schema.sql` via `executescript` only (no dirs, no colors, no system.md). All statements are
`IF NOT EXISTS`, so it is idempotent and sub-millisecond. Call it once per process at the two entry
points, only when the DB file already exists: `cli/__init__.py` `main()` right after
`paths.configure` (`:48`), and `server/app.py` `serve()` before the initial scan (`:353`).
`init_db` keeps calling the same script. Rule going forward: schema changes stay additive
(new tables / new indexes); the first non-additive change is when a `user_version` ladder gets built.

**Rejected:**
- `ALTER TABLE screens ADD COLUMN viewport/device/context` + `conditions` JSON column — needs real
  migration machinery (none exists, `CREATE IF NOT EXISTS` skips existing tables), one viewport per
  screen can't express "desktop + mobile", JSON column is unqueryable for the finalise gate.
- `PRAGMA user_version` migration ladder now — machinery for a purely additive change; YAGNI.
- "Tell users to re-run `drift init`" — works (`cmd_top.py:143-145` skips re-seed) but every
  existing project hits `no such table` until someone notices. Silent auto-heal is cheaper.
- Three `*_conditions` tables mirroring `*_variants` — triples SQL for a small feature; the
  `deltas`/`checklist_items` precedent already accepts `entity_type`+`entity_id`.
- Constraints on components/flows — roadmap says "per screen"; FK cascade keeps it clean. Revisit
  if components need responsive targets.

---

## 2. CLI shape

Conventions to match: flat hyphenated subcommands under the entity group (`set-parent`,
`flag-variant`, `cmd_entities.py:94-160`), `--id` int, screen-only commands under
`if entity_type == "screen"` (`:157-160`), result dicts `{"kind": "message"|"error"|..., "data": ...}`
rendered only by `render.py` (`cli/__init__.py:4-7`).

**Constraints (screens only) — chosen:**

```bash
drift screens set-constraint --id N --device mobile [--width 390] [--height 844] [--context "one-handed, outdoors"]
drift screens clear-constraint --id N [--device mobile]     # no --device = clear all targets
drift screens show --id N                                   # lists targets (the "list" verb)
```

`set-constraint` upserts: re-running with only `--context` keeps existing width/height (update
only passed fields). Message: `Screen #3 target mobile → 390×844 ("one-handed, outdoors")`.
`--width/--height` mirror `drift screenshot` flags (`cmd_top.py:57-58`).

Rejected: nested `drift screens constraint set|list|clear` — no third parser level exists anywhere
in the CLI; would be the only one. Rejected: `--viewport 390x844` — new string syntax + custom
parsing where `--width/--height` already exist. Rejected: separate `list-constraints` — `show`
(and `show --json`) already carries `constraints` via `_attach_extras`. Rejected: `--device` as
argparse `choices` — real targets include kiosk, tv, watch; free text, normalised lowercase.

**Conditions (screens/components/flows) — chosen:** extend `set-status`, add two commands.

```bash
drift screens set-status --id N --status approved --condition "desktop only" --condition "mobile TBD"
drift screens add-condition --id N --text "copy pending legal review"     # add to an existing approval
drift screens resolve-condition --condition-id N [--note "mobile done, v4"] [--waive]
drift screens remove-condition --condition-id N                           # entered by mistake
```

- `--condition` is repeatable (`action="append", default=[]`, same as `screenshot --class`,
  `cmd_top.py:61`). Only valid with `--status approved`; otherwise error
  `Error: --condition only applies to --status approved.`
- Ordering in dispatch: existence check → `conditions_db.add_conditions` → `update_entity(status=...)`.
- Re-approving an approved item with `--condition` appends; approving without `--condition` never
  clears existing ones.
- **Unapprove** (`--status exploring`): open conditions are kept, untouched; message appends
  `(2 open conditions kept)`. They are still true facts and resurface on re-approval.
- **Finalise**: blocked while any condition is `open`, same shape and same `--force` as the
  checklist gate (`cmd_entities.py:204-210`): `Error: screen #3 has open conditions: #7 mobile TBD.
  Resolve or waive them, or use --force.` Both gates report together when both fail.
- `resolve-condition` sets `status='resolved'` (or `'waived'` with `--waive`), `resolution=--note`,
  `resolved_at=clock.now()`. Already-closed → error, no silent overwrite.
- `add-condition` on a non-approved item is allowed (conditions can be agreed before the approve
  call); it is the generic writer, `--condition` is sugar.

Rejected: new top-level `drift approve --condition` — duplicates `set-status`, splits the approval
path drift.md already teaches (drift.md:270). Rejected: auto-drop conditions on unapprove — loses
information. Rejected: auto-resolve on finalise — finalise means "locked, no further changes"
(drift.md:276); an open "mobile TBD" contradicts that, so gate instead.

**Render (`cli/render.py`):** `_format_entity_detail` (`:72-112`) adds after `Selected`:
```
  Targets:     desktop 1440×900 — "office, mouse"; mobile 390×844 — "one-handed"
  Conditions:  [open] #7 mobile TBD   [resolved] #6 desktop only — "shipped v3"
```
`_format_context` (`:187-238`) adds `TARGETS:` and `OPEN CONDITIONS:` lines right after
`FOCUS:` — before the `GENERATE AGAINST THIS` stop, so they read as constraints.
`_format_start` (`:240-277`) adds an `OPEN CONDITIONS` section (data from `cmd_start.py:11-25`).
`_render_screen_line` (`:115-128`) appends `  ⚑ 1 open condition` when non-zero.

---

## 3. system.md rendering

Chosen: extend `_cmd_sync_system` (`cmd_top.py:182-216`) only inside the existing managed blocks —
no template change, so projects with an old `system.md` (`db/__init__.py:85-88`) work unchanged.

- DECISIONS table gains a `Targets` column; open conditions render as a list **below the table,
  still inside the DECISIONS block**. Resolved/waived ones are omitted (history lives in the DB).
- PENDING table gains a `Targets` column (exploring screens need targets most).
- Targets cell: `device W×H`, comma-joined; `device` alone if no size. Context is not in the table
  (too long); it is in `drift context`. Pipes escaped as today (`:197`).

```markdown
<!-- DECISIONS-START -->

| # | Type | Name | Status | Targets | Selected File | Rationale |
|---|------|------|--------|---------|--------------|-----------|
| 2 | component | Nav bar | finalised |  | nav-v2.html | Matches 3 screens |
| 3 | screen | Checkout | approved | desktop 1440×900, mobile 390×844 | checkout-v3.html | Single column wins |

**Open conditions**
- screen #3 Checkout — #7 mobile TBD (since 2026-12-04)
- screen #3 Checkout — #8 copy pending legal review (since 2026-12-05)

<!-- DECISIONS-END -->
```

Rejected: new `<!-- CONDITIONS-START -->` block — needs a template change old `system.md` files
never get. Rejected: `Conditions` table column — multi-item text breaks one-line rows, buries TBDs.

---

## 4. drift.md additions (exact text)

In **Approving and finalising** (after drift.md:274), add:

```markdown
**Approving with conditions** — when the user approves only part of the scope ("desktop only, mobile TBD"):

    drift screens set-status --id N --status approved --condition "desktop only" --condition "mobile TBD"
    drift screens add-condition --id N --text "..."          # later additions
    drift screens resolve-condition --condition-id N --note "how it was settled"
    drift screens resolve-condition --condition-id N --waive --note "why it no longer applies"

Never encode a condition in the rationale text — record it so it gates finalise and shows in context.
Open conditions survive `set-status exploring`. `set-status finalised` is blocked while any condition
is open (`--force` skips, same as the checklist gate).
```

In **Before every design iteration**, append to rule 1 (drift.md:154):
`Include the screen's TARGETS (device, viewport, context) and any OPEN CONDITIONS — design for every listed target; an open condition names work that is not approved yet.`

New subsection after **Setting hypothesis and focus** (drift.md:225):

```markdown
## Screen targets (constraints)

Record what a screen is designed for, once, when the screen is created or the user states it:

    drift screens set-constraint --id N --device desktop --width 1440 --height 900 --context "office, mouse"
    drift screens set-constraint --id N --device mobile --width 390 --height 844
    drift screens clear-constraint --id N [--device mobile]

Screenshot each target at its width/height (`drift screenshot --width W --height H`).
```

**CLI Reference** (after drift.md:357): add the `set-constraint`, `clear-constraint`,
`add-condition`, `resolve-condition`, `remove-condition` lines and change `set-status` to
`... --status exploring|approved|finalised [--condition "..."]... [--force]`.

Rejected (placement): one new top-level `## Constraints and conditions` section holding all of the
above — drift.md is read as a workflow (Step 1–4, pre-flight, recording, approving); a rule kept
away from the step it gates is skipped at that step. Each addition sits where the agent acts:
conditions in **Approving and finalising**, targets in pre-flight rule 1 and next to hypothesis/focus.
Rejected (placement): CLI Reference lines only — the reference gives syntax, not *when* to record,
so targets would never get set and conditions would go into the rationale.
Rejected (placement): a new pre-flight rule 0 for targets — rule 1 ("State constraints",
drift.md:154) already lists what applies to the iteration; a second list splits it.
Rejected (wording): soft phrasing ("consider recording conditions") — the agent then falls back to
the rationale field, where nothing gates finalise; hence the "Never encode … in the rationale" rule.
Rejected (wording): inline the conditions in the approval example only, without the
finalise/exploring behaviour — the agent would not know that `set-status finalised` fails or why.

---

## 5. API / UI impact (brief)

- `GET /api/screens/:id` etc. gain `constraints` / `conditions` for free via `_attach_extras`.
- New routes in `server/api.py` (regex table `:107-125`, pure `handle`):
  `PUT|DELETE /api/screens/(\d+)/constraints/([^/]+)` (body `{width,height,context}`),
  `POST /api/(screens|components|flows)/(\d+)/conditions` (`{text}`),
  `PUT /api/conditions/(\d+)` (`{status: resolved|waived, resolution}`), `DELETE /api/conditions/(\d+)`.
- Existing gap, not fixed here: `PUT /api/<type>/:id {"status":"finalised"}` (`api.py:279-286`) skips
  both the checklist gate and the new condition gate. Gate logic should move into one function
  (e.g. `conditions_db`-adjacent `finalise_blockers(entity_type, id) -> list[str]`) usable by both.
- UI v1 read-only: `ui/js/views/entity-detail.js` header (`:21`) shows target chips + open-condition
  list; `entities.js:33` shows an open-condition count badge. Mandatory screenshot check per CLAUDE.md.

---

## 6. Test plan outline

All DB tests subclass `tests.testutil.DriftDBTestCase` (`tests/testutil.py:26-34`); time via
`patch("drift.db.conditions.clock.now")` (module imports `clock`).

- `tests/test_db_conditions.py`: set_constraint upsert + partial update keeps width; device
  normalisation; empty device → ValueError; width ≤ 0 rejected; clear one vs all; screen delete
  cascades constraints; add/list/resolve/waive with pinned `resolved_at`; resolve twice → error;
  `delete_entity` removes conditions; `_attach_extras` exposes both keys (constraints only on screens).
- `tests/test_ensure_schema.py`: DB built from schema minus new tables + a screen row →
  `ensure_schema()` → tables exist, row intact; second call is a no-op.
- `tests/test_cli_conditions.py` (via `drift.cli.main(argv, io.StringIO())`, pattern in
  `tests/test_cli_lint.py`): repeatable `--condition`; `--condition` with non-approved status errors;
  exploring keeps conditions; finalise blocked / `--force` passes; `--json` payload shape.
- `tests/test_sync_system_conditions.py`: render on the default template; Targets column; open-only
  list; pipe escaping; old `system.md` without PENDING markers still works.
- `tests/test_api_conditions.py`: `api.handle(...)` routes, 404s, bad status → 400. Formatter
  line asserts for `show`/`context`/`start` live with the CLI tests.

---

## Open questions

1. Should `drift screenshot` take `--device NAME` and read width/height from the screen's constraint?
   (Natural follow-up; kept out of v1 to keep capture code untouched.)
2. Link a condition to a target device (`device` column) so "mobile TBD" is structured? v1 = free text.
3. Device presets (mobile → 390×844 when sizes omitted)? v1 = no hidden defaults.
4. Should components get constraints too, or inherit from screens that use them?

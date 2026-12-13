# Spec: screen usage context + approval with conditions

Status: **locked spec** (no code yet). Branch `feat/screen-context-conditions`, one PR.
Refs are to `origin/main` at 3b6f8a8. Replaces the earlier proposal (screen_constraints table, sync-system,
checklist gate: all gone or covered elsewhere).

Covers two CLAUDE.md "Planned Features → Collaboration / Context" items:

1. **Constraint spec per screen.** Viewport and device are already screen types (`drift/db/screen_types.py`,
   `screen_type_na`, coverage line `drift/cli/render.py:230-238`). What is missing is the *usage context*:
   one free-text field per screen ("one-handed, outdoors, glare").
2. **Approval with conditions.** Approve, but record what the approval does not cover yet
   ("desktop only", "mobile TBD"); finalising waits until every condition is closed.

Both reach Claude through `drift context --type screen --id N` (drift.md:82-89), which it reads before generating.

---

## 0. Ground truth (current code)

- Schema: `drift/data/schema.sql` builds fresh DBs (`migrate.create_fresh`, `drift/db/migrate.py:751-762`);
  `MIGRATIONS` (`migrate.py:640-655`, last step v14 `context_reads`, `:625-637`) upgrades old ones. Every CLI
  command (`drift/cli/common.py:85`) and server start runs `migrate.upgrade` first. `tests/test_schema.py`
  asserts fresh == every migration from empty (tables, sorted columns, indexes, triggers, user_version).
- Entity fields: `_VALID_FIELDS` (`drift/db/entities.py:25-28`) is the column whitelist for
  `update_entity` (`:268-315`); flows refuse `selected_file/hypothesis/focus` (`:284-287`).
- Status rules live in `update_entity` only: finalised takes nothing but a status change (`:300-302`);
  approved/finalised need a rationale, checked on transition (`:303-308`). The CLI (`drift X set`,
  `drift/cli/cmd_entities.py:104-123`) and the board (`PUT /api/{kind}/{id}`, `drift/server/api.py:93-102`,
  passes the JSON body as `**fields`) both call it, so a gate added there covers both paths.
- No checklist gate exists any more; `--force` exists only on `components add` (`cmd_entities.py:74`).
  The API already drops a `force` key from the PUT body (`api.py:95`).
- Derived entity fields come from `_attach_extras` (`entities.py:139-150`; flows return early at `:141-143`).
  `drift context`, `drift tree`, and `GET /api/{kind}[/{id}]` all read through it.
- There is **no `drift screens show` command.** Per-item views are `drift context --type T --id N`
  (`cmd_top.py:128-154`, render `render.py:272-346`) and `drift tree [--full]` (`cmd_top.py:205-216`,
  render `render.py:103-137`, `:194-227`). This spec puts the "show" output in `drift tree`.
- Deltas: the CLI never logs status changes; only the board logs `status/review/chosen/verdict`
  (`BOARD_DELTA_TYPES`, `drift/db/deltas.py:10`; drift.md:125). `SINCE LAST CONTEXT` reports only board
  deltas, added variants, hand-edited files and element edits (`drift/since.py:13-41`,
  `drift/db/context_reads.py:57-74`).
- UI: the entity sheet is `entityHead` + `aboutSection` + ... (`drift/ui/js/board/inspector-parts.js:48-66`),
  assembled in `board/board.js:235` (screens), `board/components-board.js:387`, `board/flow.js:189-190`.
  Hypothesis/focus are **read-only** there (About fact list). Status changes go through the ⋯ menu
  (`board/entity-actions.js:20-28`, `:72-76`); a 400 becomes `alert("Failed to set status: <error>")` (`:11-17`).

---

## 1. Schema + migration (step v15)

### schema.sql

`screens` (schema.sql:8-22) gains one column, appended after `sort_order` (the order an `ALTER` gives):

```sql
    sort_order    INTEGER,
    context       TEXT
);
```

New table, appended after `context_reads` (end of file):

```sql
-- ---------------------------------------------------------------------------
-- Approval conditions (v15): what an approval does not cover yet ("mobile TBD").
-- Generic over entity type, no FK (like deltas); db/entities.delete_entity removes them.
-- Finalising is refused while any row of the entity is 'open'.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS approval_conditions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT    NOT NULL CHECK(entity_type IN ('screen','component','flow')),
    entity_id   INTEGER NOT NULL CHECK(entity_id > 0),
    text        TEXT    NOT NULL CHECK(length(trim(text)) > 0),
    status      TEXT    NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','waived')),
    note        TEXT,
    created_at  TEXT    NOT NULL,
    closed_at   TEXT,
    CHECK ((status = 'open') = (closed_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_approval_conditions_entity ON approval_conditions(entity_type, entity_id);
```

- `created_at` / `closed_at` have no SQL default: written from `clock.now()` only.
- `waived` is in the CHECK from day one (widening a CHECK needs a table rebuild).
- Also fix the stale header, schema.sql:1-2, to:
  `-- drift/data/schema.sql — latest full schema; builds a brand-new DB. Older DBs reach it through drift/db/migrate.py.`

### migrate.py

Add after `_v14_context_reads` (`migrate.py:625-637`), and append
`Step(15, "screen_context_conditions", _v15_screen_context_conditions)` to `MIGRATIONS` (after `:654`):

```python
# Same text as the approval_conditions block of schema.sql.
_APPROVAL_CONDITIONS_SQL = """..."""   # the CREATE TABLE + CREATE INDEX above, verbatim


def _v15_screen_context_conditions(conn: StepConn) -> None:
    """A screen's usage context (free text) and conditions attached to an approval."""
    conn.execute("ALTER TABLE screens ADD COLUMN context TEXT")
    for stmt in split_statements(_APPROVAL_CONDITIONS_SQL):
        conn.execute(stmt)
```

`LATEST` becomes 15. Upgrade path is the existing one (backup `.drift/design.db.bak-v14`, one transaction).

Rejected (one line each): context on components/flows — no use case in code or roadmap, components have no screen
type, flows have no hypothesis/focus either; `screen_constraints` table — screen types cover viewport/device;
three per-type condition tables — `deltas` already sets the `entity_type`+`entity_id` precedent.

---

## 2. DB layer

### 2a. `drift/db/entities.py` (usage context + gate + cleanup)

- `_VALID_FIELDS` (`:25-28`) adds `"context"`.
- `update_entity` (`:268-315`) — new signature:

  ```python
  def update_entity(entity_type: str, entity_id: int, db_path=None, log_board: bool = False,
                    conditions: list[str] | None = None, **fields) -> dict | None:
  ```

  Rules, in this order, all on the one connection, before `conn.commit()`:
  1. Whitelist (`:283-287`): `context` is unknown unless `entity_type == "screen"`
     (component: `unknown |= set(fields) & {"context"}`; flow: add `"context"` to its set at `:285`).
  2. `conditions is not None` → `conditions = conditions_db.check_texts(conditions)` (ValueError on bad shape), and
     `fields.get("status") != "approved"` → `ValueError("Conditions can only be added together with status approved.")`.
     Both before the SELECT, so nothing is written.
  3. Existing not-found / locked / rationale checks unchanged (`:297-308`).
  4. **Finalise gate**, right after the rationale check:
     ```python
     if status == "finalised" and current["status"] != "finalised":
         blocker = conditions_db.finalise_blocker(conn, entity_type, entity_id)
         if blocker:
             raise ValueError(blocker)
     ```
  5. `UPDATE` (`:309`), then `conditions_db.add_in(conn, entity_type, entity_id, conditions)` when given,
     then `_log_board_changes` (`:310-311`), then commit. A failure anywhere leaves the connection uncommitted
     (closed in `finally`), so `set --status approved --condition x` without a rationale adds nothing.

  This is the single gate: CLI `set` and API PUT both call `update_entity`, so the rule and its message are
  identical on both paths. The board's finalise attempt shows the message in its existing alert.

  **No `--force`.** Waiving a condition (`resolve-condition --waive --note "why"`) is the override: one explicit
  command per condition, recorded with a reason, versus a flag that skips the gate and leaves conditions "open" on a
  locked item (drift.md:153: finalised cannot change). Matches the API, which already drops `force` (`api.py:95`).

- `_attach_extras` (`:139-150`): before the flow early return, set
  `entity["conditions"] = conditions_db.list_in(conn, entity_type, entity["id"])` for every type.
  (`context` arrives through `SELECT *` already.) One indexed query per entity; at drift scale (tens of
  entities, local SQLite) this is noise next to the existing per-entity variant/lane queries.
- `delete_entity` (`:334-345`): `conditions_db.delete_in(conn, entity_type, entity_id)` before `conn.commit()`.

### 2b. New `drift/db/conditions.py`

Leaf module: imports only `drift.clock`, `drift.db.get_db`, `drift.db.row_to_dict` (entities imports it, never the
reverse). Owns all SQL on `approval_conditions`. Row dict shape:
`{id, entity_type, entity_id, text, status, note, created_at, closed_at}`.

```python
CLOSE_STATUSES = ("resolved", "waived")

def check_texts(texts) -> list[str]:
    """Texts with every whitespace run (newlines too) collapsed to one space. ValueError("conditions
    must be a list of strings") on a non-list or non-string item; ValueError("Condition text must not be
    empty.") on a text empty after collapsing."""

def add_in(conn, entity_type: str, entity_id: int, texts: list[str]) -> list[dict]:
    """Insert one open row per text (created_at = clock.now()) on the caller's transaction; the caller
    commits. A text equal (trimmed, case-insensitive) to an open condition of the entity, or to an
    earlier text in the same call, is skipped, so re-running the same approve command adds nothing.
    Returns the rows actually added."""

def list_in(conn, entity_type: str, entity_id: int) -> list[dict]:
    """Every condition of the entity: open first, then closed; by id within each."""

def finalise_blocker(conn, entity_type: str, entity_id: int) -> str | None:
    """None when no condition is open; else the refusal message (§3)."""

def delete_in(conn, entity_type: str, entity_id: int) -> None:
    """Remove the entity's conditions (entity delete). Caller commits."""

def get_condition(condition_id: int, db_path=None) -> dict | None: ...

def close_condition(condition_id: int, status: str, note: str | None = None, db_path=None) -> dict:
    """Set status (resolved|waived), note (stripped, '' -> None), closed_at = clock.now().
    ValueError: "Condition N not found." / "Condition N is already <status>."
    status outside CLOSE_STATUSES: assert (callers pass a literal)."""
```

`entity_type` is asserted against `("screen", "component", "flow")` locally (the CHECK backs it up).

---

## 3. CLI (`drift/cli/cmd_entities.py`)

### `set` (`:104-123`) — two new options

```python
context: str | None = typer.Option(None, "--context", hidden=entity_type != "screen"),
condition: list[str] = typer.Option([], "--condition", help="Repeatable; only with --status approved"),
```

Order of checks in `set_fields`:
1. `condition` and `status != "approved"` → `Error: --condition needs --status approved.`
2. `context is not None` and `entity_type != "screen"` → `Error: --context is for screens only.`
3. Existing "give at least one of ..." (`:118-120`): the screen text gains `, --context`.
4. Existing flow hypothesis/focus check (`:121-122`).
5. `entities_db.update_entity(entity_type, id, conditions=condition or None, **fields)`; `None` → `_not_found`.

`--context ""` stores "" and every renderer treats it as unset (same as `--hypothesis ""` today).

Result: `{"kind": "entity_set", "text": "<today's update() text>", "status_changed": "status" in fields,
"item": item, "data": item}`. The `text` is today's `update()` message (`:60-64`), e.g.
`Screen #3 updated: status, rationale`. `needs-review` / `clear-needs-review` keep using `update()` unchanged.

Printed (render.py, §4):

```
Screen #3 updated: status, rationale
  Open conditions: #7 desktop only; #8 mobile TBD
```

The second line appears whenever `status` was in the fields and the entity has open conditions after the update:
after an approve with conditions, after a re-approve (dedup shows what is open), and after `--status exploring`
(shows they were kept).

Help text of `set` (`:104-105`): `Update a screen: any of --status/--rationale/--description/--name/--hypothesis/--focus/--context; --condition with --status approved`
(components: without `/--context`; flows: without `/--hypothesis/--focus/--context`).

### New `resolve-condition` (all three groups; flows have a status too)

```python
@command(app, "resolve-condition", help="Close an approval condition: resolved, or --waive")
def resolve_condition(condition_id: int = typer.Option(..., "--condition-id", min=1),
                      waive: bool = typer.Option(False, "--waive"),
                      note: str | None = typer.Option(None, "--note")) -> dict
```

| Case | Output (exit) |
|---|---|
| unknown id | `Error: Condition 9 not found.` (1) |
| condition of another type | ``Error: condition 9 is on a component; use `drift components resolve-condition`.`` (1) (mirrors `_own_variant`, `:27-37`) |
| already closed | `Error: Condition 7 is already resolved.` (1) |
| ok, with note | `Condition #7 resolved: mobile TBD — "shipped in v4"` (0) |
| ok, `--waive`, no note | `Condition #7 waived: mobile TBD` (0) |

`kind: "message"`, data = the closed condition dict.
Rejected: `add-condition` / `remove-condition` — re-running `set --status approved --condition` appends (dedup), and a
mistaken condition is waived with a note.

### Gate messages (from db; CLI prints `Error: ...`, API returns `{"error": ...}`)

- one open: `Screen 3 has 1 open condition: #8 mobile TBD. Resolve or waive it before marking it finalised.`
- several: `Screen 3 has 2 open conditions: #7 desktop only; #8 mobile TBD. Resolve or waive them before marking it finalised.`
- Type capitalised, no `#` before the entity id, as in `locked_message` (`entities.py:40-42`).

---

## 4. Rendering (`drift/cli/render.py` only)

New helper `_open_conditions(item) -> str | None`: `"#7 desktop only; #8 mobile TBD"` over rows with
`status == "open"`, None when none. Used by context, tree and `entity_set`.

### `drift context --type T --id N` (`_format_context`, `:272-346`)

Replace `:278-283` so the head block reads (each line only when set):

```
HYPOTHESIS: what we believe
FOCUS:      the order summary
CONTEXT:    one-handed, outdoors, glare

OPEN CONDITIONS (the approval does not cover these yet):
  #7  desktop only
  #8  mobile TBD

```

- `CONTEXT:` (padded to the same 12 columns) follows `FOCUS:`; the blank line after the block appears when any of
  hypothesis/focus/context is set (today: hypothesis or focus).
- `OPEN CONDITIONS` block: open rows only, any entity type, then one blank line; absent when none are open. Closed
  conditions are not printed (they are in `--json` under `item.conditions`).
- Both sit above `--- GLOBAL RULES ---` and the `--- GENERATE AGAINST THIS ---` stop: they are constraints that
  pre-flight rule 1 must state.
- `--json`: `item.context` (screens), `item.conditions` (all rows, open first). No other JSON change.

### `drift tree` (stands in for "show")

- `_render_screen_line` (`:125-137`): after the `Hypothesis:` line add `{sub}Context: {context}` when set, then
  `{sub}Open conditions: {_open_conditions(screen)}` when any are open.
- `_format_entity_summary` (`:103-122`, components and flows): right after the status line add
  `      Open conditions: ...` when any are open.

### `entity_set` formatter

`_format_entity_set(result)`: `[result["text"]]`, plus `f"  Open conditions: {open}"` when
`result["status_changed"]` and `_open_conditions(result["item"])`. Register in `_FORMATTERS` (`:371-380`).

### `SINCE LAST CONTEXT` / deltas — no change

Adding or closing a condition writes **no delta** and does not appear in `SINCE LAST CONTEXT`: in v1 conditions are
written only by the CLI (i.e. Claude), CLI writes never log deltas (drift.md:125), and open conditions are printed
on every context run as state. If the board ever writes conditions, that change adds a board delta type
`condition` to `BOARD_DELTA_TYPES` (`deltas.py:8-10`).

---

## 5. API (`drift/server/api.py`)

No new routes, no handler change.

- `GET /api/screens|components|flows[/{id}]`: entities carry `conditions` (all rows), screens carry `context`.
- `PUT /api/{kind}/{id}` (`:93-102`):
  - `{"context": "..."}` sets a screen's context; on components/flows → 400 `Unknown component fields: {'context'}`.
  - `{"status": "finalised"}` with an open condition → 400 with the §3 gate message.
  - `{"status": "approved", "conditions": ["mobile TBD"]}` (plus rationale if none stored) adds conditions: the
    body is passed as `**fields`, so `conditions` binds to the new parameter. No UI caller in v1; validated by
    `check_texts` → 400 on a non-list / blank text, 400 without `"status": "approved"`.
- Board status changes keep logging a `status` delta (`log_board=True`); nothing new is logged.

Rejected: `POST /api/conditions/{id}/close` — no UI caller in v1 (§6).

---

## 6. UI (read-only in v1)

Files: `drift/ui/js/board/inspector-parts.js`, `board/board.js`, `board/components-board.js`, `board/flow.js`.
No CSS change (reuses `.rv`, `.delta-list`, `.delta-row`, `.delta-time`). No new buttons, so no new
`data-tip` / `data-key` / help-card rows.

- `aboutSection` (`inspector-parts.js:60-66`): add `["Context", entity.context]` between Focus and Rationale.
  Read-only, like hypothesis/focus.
- `entityHead` (`:48-58`): one more chip after needs-review, when `open > 0`:
  `h("span", { class: "rv" }, `${open} open condition${open === 1 ? "" : "s"}`)`.
- New export `conditionsSection(entity)`: `null` when `entity.conditions` is empty or missing; else
  `sheetSection(`Conditions · ${open} open`, h("div", { class: "delta-list" }, rows))`, one row per condition in API
  order, built like `deltaRow` (`:37-45`): `delta-time` span = `#7`; text = `mobile TBD` when open,
  `Resolved: desktop only — shipped v3` / `Waived: mobile TBD` when closed (` — note` only when set).
- Insert `conditionsSection(x)` right after `aboutSection(x)` in `board.js:235`, `components-board.js:387`,
  `flow.js:190`.

Why read-only: closing a condition on the board would need a new board delta type plus `SINCE LAST CONTEXT`
plumbing so Claude learns of it, and the board's approve path has no place to enter conditions either. The user
says "mobile is done" and Claude runs `resolve-condition`. Finalising on the board with an open condition shows the
gate message in the existing alert.

Verification per CLAUDE.md "UI Verification": scratch project `/tmp/drift-dev`, a screen with context + one open
and one resolved condition; screenshot the screen board's entity sheet at ~1210×650; also a component and a flow sheet.

---

## 7. drift.md (exact edits)

1. **Step 4 — Report to user** (drift.md:45): after "items flagged needs-review;" insert `approved items with open conditions;`.
2. **Pre-flight rule 1** (drift.md:85), replace the line with:
   ```markdown
   1. **State constraints** — which patterns from hypothesis, focus, usage context, open conditions, global rules, and recent changes apply. Be explicit: "The hypothesis is X. The focus is Y. It is used Z. Still open: W. These recent rejections apply: V." `CONTEXT:` is how and where the screen is used: design for it (touch targets, contrast, reading distance). `OPEN CONDITIONS` name what the approval does not cover yet: work on them, and do not undo what was approved.
   ```
3. **Hypothesis and focus** (drift.md:127-133): lead becomes
   `**Hypothesis, focus and usage context** — set them when first working on an item or when the user states a goal or how the screen is used:`;
   the code block becomes
   ```bash
   drift screens set --id N --hypothesis "what we believe and want to test" --focus "which part of the design to focus on" --context "how and where it is used"
   ```
   and after "Focus = where to concentrate." insert
   `Context = the situation of use (screens only), e.g. "one-handed, outdoors, glare"; viewport and device are screen types, not context.`
4. **Approving** (after drift.md:151), new paragraph:
   ````markdown
   **Approving with conditions** — when the user approves only part of it ("desktop only, mobile TBD"), record each open point as a condition in the same command:

   ```bash
   drift screens set --id N --rationale "why" --status approved --condition "desktop only" --condition "mobile TBD"
   drift screens resolve-condition --condition-id N --note "how it was settled"
   drift screens resolve-condition --condition-id N --waive --note "why it no longer applies"
   ```

   `--condition` (repeatable) only goes with `--status approved`; re-running it on an approved item adds new conditions and skips ones already open. Never write a condition into the rationale. Open conditions stay when the status goes back to exploring, show in `drift context` and `drift tree`, and close only through `resolve-condition`.
   ````
5. **Finalising** (drift.md:153): after "(rationale must already exist)" insert
   `; drift also refuses while any condition is open: resolve or waive each first (there is no override)`.
6. **CLI Reference**: drift.md:186 becomes
   `drift screens set --id N [--status exploring|approved|finalised] [--rationale "..."] [--description "..."] [--name "..."] [--hypothesis "..."] [--focus "..."] [--context "..."] [--condition "..."]...   # any combination, at least one; flows have no --hypothesis/--focus; --context: screens only; --condition: only with --status approved`
   and after drift.md:195 add
   `drift screens resolve-condition --condition-id N [--waive] [--note "..."]   # close an approval condition (all three types)`
7. **Dashboard → Screens** (drift.md:278), append:
   `The screen's own sheet (click the board's name) shows About (description, hypothesis, focus, context, rationale), then Conditions: the open ones and the closed ones with their note, read-only; the header counts the open ones. Components and flows show Conditions the same way.`

README.md: no change (it names the lifecycle, not the fields; nothing in it becomes wrong).

---

## 8. Test plan (stdlib unittest)

### `tests/test_schema.py` — new class `UpgradeFromV14`

- Empty DB → `migrate.upgrade(path, migrate.MIGRATIONS[:14])` → insert a screen row (with hypothesis) →
  `migrate.upgrade(path)` → `user_version == migrate.LATEST == 15`, row intact with `context IS NULL`,
  `approval_conditions` exists and is empty, result's backup file exists.
- Existing `FreshMatchesMigrated` covers schema.sql == v15 ladder (must pass unchanged).

### New `tests/test_conditions.py`

Real `python -m drift.cli` subprocesses + a real `drift serve` in a temp project. Copy the helper pattern of
`tests/test_board_verdicts.py:48-125`; do not import its base class (discovery would run its tests twice).
Fixture: `init`, screen #1 "S" with `a.html`, rationale set.

- `ScreenContext`: `set --context` → `CONTEXT:    ...` in context text, `item.context` in `--json`, `Context:` in
  `tree`; `components set --context` / `flows set --context` → exit 1 `Error: --context is for screens only.`;
  `--context` on a finalised screen → locked error; `--context ""` or whitespace-only → stored NULL, no `CONTEXT:` line; context whitespace runs collapse to one space; API PUT `{"context"}` on a
  screen 200, on a component 400.
- `ApproveWithConditions`: two `--condition` → two open rows and the `Open conditions:` line; `--condition` with
  `--status exploring` and with no `--status` → exit 1 `Error: --condition needs --status approved.`, nothing written;
  approve without rationale + `--condition` → exit 1, zero rows (atomic); re-approve with one new and one repeated text
  (other case/whitespace) → one row added; `--status exploring` keeps rows open and prints the line; context text has
  the `OPEN CONDITIONS` block with only open rows; `tree` shows `Open conditions:` for a screen and a component
  (`components add --force`).
- `FinaliseGate`: CLI finalise with open conditions → exit 1, exact §3 message (singular and plural), status
  unchanged; after `resolve-condition` of one and `--waive` of the other → finalise succeeds; API PUT
  `{"status":"finalised"}` → 400, same message, no `status` delta logged; API PUT with `"conditions": "x"` / `[""]` /
  without approved status → 400; with approved status → 200 and rows added.
- `ResolveCondition`: resolved with note → message text and `--json` row (`status`, `note`, `closed_at` matching
  `^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$`); waive without note; second resolve → `Error: Condition N is already resolved.`;
  unknown id; `components resolve-condition` on a screen condition → type error; `--note "  "` stored as null.
- `CleanupAndDeltas`: `screens delete` removes its conditions (count rows with Python `sqlite3` on
  `.drift/design.db`); adding/closing conditions logs no delta (`GET /api/screens/1/deltas` unchanged) and the next
  `drift context` prints `Since last context: no changes.`

UI: no harness for sheets; verified by screenshot (§6). Full suite stays green
(`uv run python -m unittest discover -s tests -t .`).

---

## 9. Build order

1. schema.sql + `_v15` step + `UpgradeFromV14`; `test_schema` green.
2. `db/conditions.py`; `entities.py` (field, `conditions` param, gate, attach, delete).
3. `cmd_entities.py` (`set` options, `resolve-condition`) + `render.py` (context, tree, `entity_set`).
4. UI (`inspector-parts.js` + three call sites); screenshot check.
5. drift.md edits; `tests/test_conditions.py`; full suite.

## Pre-existing issue found (out of scope, flag only)

`api.update_entity` passes the raw JSON body as `**fields` (`api.py:99`), so body keys `db_path` and `log_board`
bind to `update_entity`'s own parameters (`entities.py:268`): `{"db_path": "/some/file.db", ...}` makes the server
open an arbitrary SQLite path. The new `conditions` parameter is safe (validated), but the handler should pop
`db_path`/`log_board` (or `update_entity` should take `fields: dict`). Separate fix.

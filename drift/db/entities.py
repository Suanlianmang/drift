"""
db/entities.py — CRUD for the three entity types: screen, component, flow.

All three share an identical shape (name/description/rationale/needs_review/status;
screens and components add hypothesis, focus and selected_file), so this module is generic
over `entity_type` rather than tripling the same functions three times.
"""

import sqlite3

from drift import clock
from drift.db import conditions as conditions_db
from drift.db import flows, get_db, row_to_dict, screen_types

ENTITY_TYPES = ("screen", "component", "flow")

TABLE = {"screen": "screens", "component": "components", "flow": "flows"}
# Entity types that have variants (design files). A flow has none: it is a graph of screens (db/flows.py).
VARIANT_TYPES = ("screen", "component")
FK_COLUMN = {
    "screen": "screen_id",
    "component": "component_id",
}

_VALID_STATUSES = {"exploring", "approved", "finalised"}
EDITABLE_FIELDS = {
    "name", "description", "selected_file", "rationale",
    "status", "hypothesis", "focus", "needs_review", "context",
}


def _assert_entity_type(entity_type: str) -> None:
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"


def _assert_positive_id(value: int, label: str) -> None:
    assert isinstance(value, int), f"{label} must be int: {value!r}"
    assert value > 0, f"{label} must be positive: {value}"


def locked_message(entity_type: str, entity_id: int) -> str:
    return (f"{entity_type.capitalize()} {entity_id} is finalised (locked). "
            f"Set its status back to approved or exploring to change it.")


def assert_open(conn, entity_type: str, entity_id: int) -> None:
    """ValueError when the entity is missing or finalised (the drift skill: finalised means locked, no further changes)."""
    row = conn.execute(f"SELECT status FROM {TABLE[entity_type]} WHERE id = ?", (entity_id,)).fetchone()
    if row is None:
        raise ValueError(f"{entity_type.capitalize()} {entity_id} not found.")
    if row["status"] == "finalised":
        raise ValueError(locked_message(entity_type, entity_id))


def require_open(entity_type: str, entity_id: int, db_path=None) -> None:
    """assert_open on its own connection: for callers that must check before touching files."""
    _assert_entity_type(entity_type)
    conn = get_db(db_path)
    try:
        assert_open(conn, entity_type, entity_id)
    finally:
        conn.close()


def variant_dict(row: sqlite3.Row) -> dict:
    """A variants row as a dict: the one set parent column stays, the NULL one goes; adds entity_type/entity_id."""
    d = row_to_dict(row)
    set_types = [t for t, col in FK_COLUMN.items() if d[col] is not None]
    assert len(set_types) == 1, f"variant {d['id']} must have exactly one parent"
    entity_type = set_types[0]
    for t, col in FK_COLUMN.items():
        if t != entity_type:
            del d[col]
    if entity_type != "screen":
        d.pop("screen_type_id", None)  # only screen variants have a screen type
    d["entity_type"] = entity_type
    d["entity_id"] = d[FK_COLUMN[entity_type]]
    return d


def _fetch_variants(conn: sqlite3.Connection, entity_type: str, entity_id: int) -> list[dict]:
    fk = FK_COLUMN[entity_type]
    cursor = conn.execute(
        f"SELECT v.*, p.x AS pos_x, p.y AS pos_y FROM variants v "
        f"LEFT JOIN board_positions p ON p.variant_id = v.id "
        f"WHERE v.{fk} = ? ORDER BY v.created_at, v.id",
        (entity_id,),
    )
    verdicts = _latest_verdicts(conn, fk, entity_id)
    out = []
    for r in cursor.fetchall():
        d = variant_dict(r)
        x, y = d.pop("pos_x"), d.pop("pos_y")
        d["pos"] = None if x is None else {"x": x, "y": y}
        d["verdict"] = verdicts.get(d["id"])
        out.append(d)
    return out


def _latest_verdicts(conn: sqlite3.Connection, fk: str, entity_id: int) -> dict[int, dict]:
    """variant id -> its latest board verdict {outcome_type, reason, created_at}, for one parent's variants."""
    rows = conn.execute(
        f"SELECT d.variant_id, d.outcome_type, d.reason, d.created_at FROM deltas d "
        f"JOIN variants v ON v.id = d.variant_id "
        f"WHERE d.type = 'verdict' AND v.{fk} = ? ORDER BY d.id",
        (entity_id,),
    ).fetchall()
    return {r["variant_id"]: {"outcome_type": r["outcome_type"], "reason": r["reason"], "created_at": r["created_at"]}
            for r in rows}


def _fetch_screen_components(conn: sqlite3.Connection, screen_id: int) -> list[dict]:
    cursor = conn.execute(
        """
        SELECT DISTINCT c.id, c.name
        FROM component_usage cu
        JOIN components c ON c.id = cu.component_id
        WHERE cu.screen_id = ?
        ORDER BY c.name
        """,
        (screen_id,),
    )
    return [row_to_dict(r) for r in cursor.fetchall()]


def _fetch_component_used_in(conn: sqlite3.Connection, component_id: int) -> list[dict]:
    cursor = conn.execute(
        """
        SELECT s.id, s.name, s.selected_file, cu.file
        FROM component_usage cu
        JOIN screens s ON s.id = cu.screen_id
        WHERE cu.component_id = ?
        ORDER BY s.name, s.id
        """,
        (component_id,),
    )
    screens: dict[int, dict] = {}
    for row in cursor.fetchall():
        screen = screens.setdefault(row["id"], {"id": row["id"], "name": row["name"], "files": set()})
        if row["file"]:
            screen["files"].add(row["file"])
        screen["selected_file"] = row["selected_file"]
    result = []
    for screen in screens.values():
        selected_file = screen.pop("selected_file")
        files = sorted(screen["files"] - {selected_file})
        screen["files"] = ([selected_file] if selected_file in screen["files"] else []) + files
        result.append(screen)
    return result


def _attach_extras(conn: sqlite3.Connection, entity_type: str, entity: dict) -> dict:
    """Attach type-specific derived fields (variants, components/used_in, a flow's steps)."""
    entity["conditions"] = conditions_db.list_in(conn, entity_type, entity["id"])
    if entity_type == "flow":
        entity.update(flows.graph_in(conn, entity["id"]))
        return entity
    entity["variants"] = _fetch_variants(conn, entity_type, entity["id"])
    if entity_type == "screen":
        entity["components"] = _fetch_screen_components(conn, entity["id"])
        entity["lanes"] = _fetch_lanes(conn, entity["id"], entity["variants"])
    else:
        entity["used_in"] = _fetch_component_used_in(conn, entity["id"])
    return entity


def _fetch_lanes(conn: sqlite3.Connection, screen_id: int, variants: list[dict]) -> list[dict]:
    """One lane per screen type, smallest first (width, height, id; mock B) with the ids of its variants.

    A type with no variant is still a lane, with [] ids: the board draws it an
    empty frame (d-076), or an N/A one when the screen is marked N/A for it ("na"). Every variant lands in exactly one lane because the
    schema makes screen_type_id NOT NULL for screen variants.
    """
    assert isinstance(variants, list), "variants must be a list"
    rows = conn.execute("SELECT id, name, width, height FROM screen_types ORDER BY width, height, id").fetchall()
    na_ids = screen_types.na_type_ids_in(conn, screen_id)
    lanes = [
        {
            "type_id": row["id"], "name": row["name"], "width": row["width"], "height": row["height"],
            "variant_ids": [v["id"] for v in variants if v["screen_type_id"] == row["id"]],
            "na": row["id"] in na_ids,
        }
        for row in rows
    ]
    assert sum(len(lane["variant_ids"]) for lane in lanes) == len(variants), "every variant must sit in one lane"
    return lanes


# Manually ordered entities first (sort_order), then the rest in creation order.
_LIST_ORDER = "sort_order IS NULL, sort_order, created_at, id"


def list_entities(entity_type: str, db_path=None) -> list[dict]:
    """Return all entities of a type, each with variants and its extra fields."""
    _assert_entity_type(entity_type)
    table = TABLE[entity_type]

    conn = get_db(db_path)
    rows = conn.execute(f"SELECT * FROM {table} ORDER BY {_LIST_ORDER}").fetchall()
    result = [_attach_extras(conn, entity_type, row_to_dict(r)) for r in rows]
    conn.close()

    assert isinstance(result, list), "list_entities must return a list"
    return result


def set_list_order(entity_type: str, ids: list[int], db_path=None) -> None:
    """Save the list-board order: `ids` must be exactly every id of the type, each once."""
    _assert_entity_type(entity_type)
    assert isinstance(ids, list), "ids must be a list"
    table = TABLE[entity_type]
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise ValueError("ids must be integers")

    conn = get_db(db_path)
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = {r["id"] for r in conn.execute(f"SELECT id FROM {table}")}
        if len(ids) != len(set(ids)) or set(ids) != existing:
            raise ValueError(f"ids must list every {entity_type} exactly once")
        conn.executemany(f"UPDATE {table} SET sort_order = ? WHERE id = ?", [(n, i) for n, i in enumerate(ids)])
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def get_entity(entity_type: str, entity_id: int, db_path=None) -> dict | None:
    """Return a single entity with derived fields, or None if not found."""
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")
    table = TABLE[entity_type]

    conn = get_db(db_path)
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entity_id,)).fetchone()
    if row is None:
        conn.close()
        return None

    entity = _attach_extras(conn, entity_type, row_to_dict(row))
    conn.close()
    return entity


def get_entity_by_name(entity_type: str, name: str, db_path=None) -> dict | None:
    """Find an entity by exact name (case-insensitive)."""
    _assert_entity_type(entity_type)
    assert name and name.strip(), "name must not be empty"
    needle = name.strip().lower()
    for item in list_entities(entity_type, db_path):
        if item["name"].lower() == needle:
            return item
    return None


def create_entity(entity_type: str, name: str, description: str | None = None, db_path=None) -> dict:
    """Insert a new entity and return it as a dict."""
    _assert_entity_type(entity_type)
    assert name and name.strip(), "name must not be empty"
    table = TABLE[entity_type]

    conn = get_db(db_path)
    cursor = conn.execute(
        f"INSERT INTO {table} (name, description) VALUES (?, ?)",
        (name.strip(), description),
    )
    entity_id = cursor.lastrowid
    assert entity_id is not None, f"INSERT into {table} returned no rowid"
    conn.commit()

    result = get_entity(entity_type, entity_id, db_path)
    conn.close()

    assert result is not None, f"Newly created {entity_type} {entity_id} not found"
    return result


def update_entity(entity_type: str, entity_id: int, db_path=None, log_board: bool = False,
                  conditions: list[str] | None = None, **fields) -> dict | None:
    """Update allowed fields on an entity. Returns updated entity or None.

    log_board: the board is the caller; a status or needs-review change is logged as a delta in
    the same transaction as the update (and not at all when the value does not change).
    conditions: texts recorded as open approval conditions, only together with status approved.
    Finalising is refused while any condition of the entity is open.
    """
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")

    # This whitelist is the only thing standing between an arbitrary JSON
    # body key (api.py's _update_entity passes **data straight through) and
    # the column list interpolated into the UPDATE below — assert is wrong
    # here because `python -O` strips it, turning the whitelist into a no-op
    # and this into a SQL-injection-via-arbitrary-column-name.
    unknown = set(fields) - EDITABLE_FIELDS
    if entity_type == "flow":
        unknown |= set(fields) & {"selected_file", "hypothesis", "focus", "context"}
    elif entity_type == "component":
        unknown |= set(fields) & {"context"}
    if unknown:
        raise ValueError(f"Unknown {entity_type} fields: {unknown}")
    if "status" in fields and fields["status"] not in _VALID_STATUSES:
        raise ValueError(f"Invalid status: {fields['status']!r}")
    if conditions is not None:
        conditions = conditions_db.check_texts(conditions)
        if fields.get("status") != "approved":
            raise ValueError("Conditions can only be added together with status approved.")
    if not fields:
        raise ValueError("At least one field required for update.")
    if "context" in fields:
        # Same one-line rule as condition text; whitespace-only means unset.
        context = fields["context"]
        fields["context"] = " ".join(context.split()) or None if isinstance(context, str) else context

    table = TABLE[entity_type]
    assignments = ", ".join(f"{col} = ?" for col in fields)
    values = list(fields.values()) + [clock.now(), entity_id]

    conn = get_db(db_path)
    try:
        current = conn.execute(f"SELECT status, rationale, needs_review FROM {table} WHERE id = ?", (entity_id,)).fetchone()
        if current is None:
            return None
        # A finalised item only takes a status change (to reopen it).
        if current["status"] == "finalised" and set(fields) - {"status"}:
            raise ValueError(locked_message(entity_type, entity_id))
        status = fields.get("status")
        if status in ("approved", "finalised") and status != current["status"]:
            rationale = fields["rationale"] if "rationale" in fields else current["rationale"]
            if not (rationale or "").strip():
                raise ValueError(f"{entity_type.capitalize()} {entity_id} has no rationale. "
                                 f"Record why this design won before marking it {status}.")
        if status == "finalised" and current["status"] != "finalised":
            blocker = conditions_db.finalise_blocker(conn, entity_type, entity_id)
            if blocker:
                raise ValueError(blocker)
        conn.execute(f"UPDATE {table} SET {assignments}, updated_at = ? WHERE id = ?", values)
        if conditions is not None:
            conditions_db.add_in(conn, entity_type, entity_id, conditions)
        if log_board:
            _log_board_changes(conn, entity_type, entity_id, current, fields)
        conn.commit()
    finally:
        conn.close()
    return get_entity(entity_type, entity_id, db_path)


def _log_board_changes(conn, entity_type: str, entity_id: int, before, fields: dict) -> None:
    """Status and needs-review deltas for one board update, on the update's own connection."""
    from drift.db import deltas  # deltas imports this module

    status = fields.get("status")
    if status is not None and status != before["status"]:
        # The reason is the rationale sent with the change, else (for a status other than
        # exploring) the one already on the entity.
        reason = fields["rationale"] if "rationale" in fields else (before["rationale"] if status != "exploring" else None)
        deltas.add_delta(entity_type, entity_id, "status", from_val=before["status"], to_val=status,
                         reason=(reason or "").strip() or None, allow_finalised=True, conn=conn)
    if "needs_review" in fields and bool(fields["needs_review"]) != bool(before["needs_review"]):
        deltas.add_delta(entity_type, entity_id, "review", to_val="marked" if fields["needs_review"] else "cleared",
                         allow_finalised=True, conn=conn)


def delete_entity(entity_type: str, entity_id: int, db_path=None) -> bool:
    """Delete an entity and cascade its variants (a flow: its steps and arrows). Returns True if deleted."""
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")
    table = TABLE[entity_type]

    conn = get_db(db_path)
    try:
        cursor = conn.execute(f"DELETE FROM {table} WHERE id = ?", (entity_id,))
        deleted = cursor.rowcount > 0
        conditions_db.delete_in(conn, entity_type, entity_id)
        if deleted:
            conn.execute("DELETE FROM notes WHERE entity_type = ? AND entity_id = ?", (entity_type, entity_id))
        conn.commit()
    finally:
        conn.close()
    return deleted


def clear_scanned_usage_for_file(file: str, db_path=None) -> None:
    """Delete scanned component_usage rows recorded for a given screen file (scan prelude).

    Mirrors elements_db.clear_usage_for_file: the scanner deletes stale
    scanned rows before re-inserting, so a removed `rel="drift-component"`
    include doesn't leave a phantom link behind.
    """
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    conn.execute("DELETE FROM component_usage WHERE file = ?", (file,))
    conn.commit()
    conn.close()


def add_scanned_component_usage(component_ids: list[int], screen_id: int, file: str, db_path=None) -> None:
    """Record that a screen's file includes these components."""
    conn = get_db(db_path)
    conn.executemany(
        "INSERT OR IGNORE INTO component_usage (component_id, screen_id, file) VALUES (?, ?, ?)",
        [(component_id, screen_id, file) for component_id in component_ids],
    )
    conn.commit()
    conn.close()

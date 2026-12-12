"""
db/entities.py — CRUD for the three entity types: screen, component, flow.

All three share an identical shape (name/description/usage/
rationale/hypothesis/focus/needs_review/status; screens and components add selected_file), so this module is generic
over `entity_type` rather than tripling the same functions three times.
Every function takes an explicit db_path so tests can pass ":memory:".
"""

import sqlite3

from drift import clock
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
_VALID_FIELDS = {
    "name", "description", "usage", "selected_file", "rationale",
    "status", "hypothesis", "focus", "needs_review",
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
    """ValueError when the entity is missing or finalised (drift.md: finalised means locked, no further changes)."""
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
    out = []
    for r in cursor.fetchall():
        d = variant_dict(r)
        x, y = d.pop("pos_x"), d.pop("pos_y")
        d["pos"] = None if x is None else {"x": x, "y": y}
        out.append(d)
    return out


def _fetch_screen_children(conn: sqlite3.Connection, screen_id: int) -> list[int]:
    cursor = conn.execute(
        "SELECT id FROM screens WHERE parent_id = ? ORDER BY created_at, id", (screen_id,)
    )
    return [row["id"] for row in cursor.fetchall()]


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
        SELECT DISTINCT s.id, s.name
        FROM component_usage cu
        JOIN screens s ON s.id = cu.screen_id
        WHERE cu.component_id = ?
        ORDER BY s.name
        """,
        (component_id,),
    )
    return [row_to_dict(r) for r in cursor.fetchall()]


def _attach_extras(conn: sqlite3.Connection, entity_type: str, entity: dict) -> dict:
    """Attach type-specific derived fields (variants, children/used_in, a flow's steps/edges)."""
    if entity_type == "flow":
        entity.update(flows.graph_in(conn, entity["id"]))
        return entity
    entity["variants"] = _fetch_variants(conn, entity_type, entity["id"])
    if entity_type == "screen":
        entity["children"] = _fetch_screen_children(conn, entity["id"])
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


def create_entity(entity_type: str, name: str, description: str | None = None,
                   usage: str | None = None, db_path=None) -> dict:
    """Insert a new entity and return it as a dict."""
    _assert_entity_type(entity_type)
    assert name and name.strip(), "name must not be empty"
    table = TABLE[entity_type]

    conn = get_db(db_path)
    cursor = conn.execute(
        f"INSERT INTO {table} (name, description, usage) VALUES (?, ?, ?)",
        (name.strip(), description, usage),
    )
    entity_id = cursor.lastrowid
    assert entity_id is not None, f"INSERT into {table} returned no rowid"
    conn.commit()

    result = get_entity(entity_type, entity_id, db_path)
    conn.close()

    assert result is not None, f"Newly created {entity_type} {entity_id} not found"
    return result


def update_entity(entity_type: str, entity_id: int, db_path=None, **fields) -> dict | None:
    """Update allowed fields on an entity. Returns updated entity or None."""
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")
    assert fields, "At least one field required for update"

    # This whitelist is the only thing standing between an arbitrary JSON
    # body key (api.py's _update_entity passes **data straight through) and
    # the column list interpolated into the UPDATE below — assert is wrong
    # here because `python -O` strips it, turning the whitelist into a no-op
    # and this into a SQL-injection-via-arbitrary-column-name.
    unknown = set(fields) - _VALID_FIELDS
    if entity_type == "flow" and "selected_file" in fields:
        unknown.add("selected_file")
    if unknown:
        raise ValueError(f"Unknown {entity_type} fields: {unknown}")
    if "status" in fields and fields["status"] not in _VALID_STATUSES:
        raise ValueError(f"Invalid status: {fields['status']!r}")

    table = TABLE[entity_type]
    assignments = ", ".join(f"{col} = ?" for col in fields)
    values = list(fields.values()) + [clock.now(), entity_id]

    conn = get_db(db_path)
    try:
        current = conn.execute(f"SELECT status, rationale FROM {table} WHERE id = ?", (entity_id,)).fetchone()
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
        conn.execute(f"UPDATE {table} SET {assignments}, updated_at = ? WHERE id = ?", values)
        conn.commit()
    finally:
        conn.close()
    return get_entity(entity_type, entity_id, db_path)


def delete_entity(entity_type: str, entity_id: int, db_path=None) -> bool:
    """Delete an entity and cascade its variants (a flow: its steps and arrows). Returns True if deleted."""
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")
    table = TABLE[entity_type]

    conn = get_db(db_path)
    cursor = conn.execute(f"DELETE FROM {table} WHERE id = ?", (entity_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def _would_create_cycle(conn: sqlite3.Connection, screen_id: int, parent_id: int) -> bool:
    """True if walking parent_id up to the root ever reaches screen_id.

    Bounded by the number of screens — no recursion, a fixed work loop with
    an explicit step cap, same shape as get_screen_tree's traversal.
    """
    max_steps = conn.execute("SELECT COUNT(*) AS n FROM screens").fetchone()["n"] + 1
    current = parent_id
    steps = 0
    while current is not None and steps < max_steps:
        if current == screen_id:
            return True
        row = conn.execute("SELECT parent_id FROM screens WHERE id = ?", (current,)).fetchone()
        current = row["parent_id"] if row is not None else None
        steps += 1
    assert steps <= max_steps, "screen ancestor walk exceeded entity count — cycle already present?"
    return False


def set_screen_parent(screen_id: int, parent_id: int | None, db_path=None) -> dict | None:
    """Set or clear the parent of a screen. Returns updated screen or None."""
    _assert_positive_id(screen_id, "screen_id")
    assert parent_id is None or isinstance(parent_id, int), f"parent_id must be int or None: {parent_id!r}"
    if parent_id == screen_id:
        raise ValueError("A screen cannot be its own parent")

    conn = get_db(db_path)
    exists = conn.execute("SELECT 1 FROM screens WHERE id = ?", (screen_id,)).fetchone()
    if exists is None:
        conn.close()
        return None

    if parent_id is not None and _would_create_cycle(conn, screen_id, parent_id):
        conn.close()
        raise ValueError(f"Screen {parent_id} is a descendant of screen {screen_id} — would create a cycle")

    conn.execute(
        "UPDATE screens SET parent_id = ?, updated_at = ? WHERE id = ?",
        (parent_id, clock.now(), screen_id),
    )
    conn.commit()
    result = get_entity("screen", screen_id, db_path)
    conn.close()
    return result


def get_screen_tree(db_path=None) -> list[dict]:
    """Return root screens with nested 'children' built via adjacency list (no recursive SQL)."""
    conn = get_db(db_path)
    all_rows = [row_to_dict(r) for r in conn.execute("SELECT * FROM screens ORDER BY created_at, id").fetchall()]
    conn.close()

    children_by_parent: dict[int | None, list[dict]] = {}
    for screen in all_rows:
        children_by_parent.setdefault(screen["parent_id"], []).append(screen)

    # Bounded by number of screens — no recursion, breadth-first via a work queue.
    roots = children_by_parent.get(None, [])
    queue = list(roots)
    steps = 0
    max_steps = len(all_rows) + 1
    while queue and steps < max_steps:
        node = queue.pop(0)
        node["children"] = children_by_parent.get(node["id"], [])
        queue.extend(node["children"])
        steps += 1
    assert steps <= max_steps, "screen tree traversal exceeded entity count — cycle?"

    return roots


def link_component_screen(component_id: int, screen_id: int, db_path=None) -> bool:
    """Manually link a component to a screen. INSERT OR IGNORE — always True.

    Uses '' (not NULL) for the manual link's file: SQLite treats every NULL
    as distinct from every other NULL, so the UNIQUE(component_id, screen_id,
    origin, file) index never matched on repeat calls with file=NULL and
    INSERT OR IGNORE silently inserted a duplicate row every time.
    """
    _assert_positive_id(component_id, "component_id")
    _assert_positive_id(screen_id, "screen_id")

    conn = get_db(db_path)
    conn.execute(
        "INSERT OR IGNORE INTO component_usage (component_id, screen_id, origin, file) "
        "VALUES (?, ?, 'manual', '')",
        (component_id, screen_id),
    )
    conn.commit()
    conn.close()
    return True


def clear_scanned_usage_for_file(file: str, db_path=None) -> None:
    """Delete scanned component_usage rows recorded for a given screen file (scan prelude).

    Mirrors elements_db.clear_usage_for_file: the scanner deletes stale
    scanned rows before re-inserting, so a removed `rel="drift-component"`
    include doesn't leave a phantom link behind. Manual links (origin
    'manual') are never touched here.
    """
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    conn.execute("DELETE FROM component_usage WHERE file = ? AND origin = 'scanned'", (file,))
    conn.commit()
    conn.close()


def unlink_component_screen(component_id: int, screen_id: int, db_path=None) -> bool:
    """Remove manual links between a component and a screen. Returns True if any removed."""
    _assert_positive_id(component_id, "component_id")
    _assert_positive_id(screen_id, "screen_id")

    conn = get_db(db_path)
    cursor = conn.execute(
        "DELETE FROM component_usage WHERE component_id = ? AND screen_id = ? AND origin = 'manual'",
        (component_id, screen_id),
    )
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted

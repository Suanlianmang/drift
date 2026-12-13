"""
db/context_reads.py — when `drift context` last ran, and what changed since.

A stamp is kept per entity, plus one for the whole project (entity_type 'project', id 0).
All times are UTC "YYYY-MM-DD HH:MM:SS" text. Each stamp keeps id watermarks (highest delta,
variant, param-history and note ids at that moment); "since" is every row with a higher id, exact even
within one second. read_at is only for age text and file mtimes.
"""

from drift import clock
from drift.db import get_db, row_to_dict
from drift.db.deltas import BOARD_DELTA_TYPES
from drift.db.entities import ENTITY_TYPES, FK_COLUMN, TABLE

PROJECT = "project"
_BOARD_MARKS = ", ".join("?" * len(BOARD_DELTA_TYPES))


def _assert_scope(entity_type: str, entity_id: int) -> None:
    assert entity_type in ENTITY_TYPES or entity_type == PROJECT, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id >= 0, f"entity_id must be non-negative int: {entity_id!r}"
    assert (entity_type == PROJECT) == (entity_id == 0), "project scope uses id 0, entities use ids above 0"


def last_read(entity_type: str, entity_id: int, db_path=None) -> dict | None:
    """The previous stamp for this scope ({read_at, last_delta_id, ...}), or None on the first run."""
    _assert_scope(entity_type, entity_id)
    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM context_reads WHERE entity_type = ? AND entity_id = ?",
                       (entity_type, entity_id)).fetchone()
    conn.close()
    return None if row is None else row_to_dict(row)


def stamp(entity_type: str, entity_id: int, db_path=None) -> dict:
    """Record that context was read just now, with the current id watermarks. Returns the new stamp."""
    _assert_scope(entity_type, entity_id)
    conn = get_db(db_path)
    marks = {}
    for column, table in (("last_delta_id", "deltas"), ("last_variant_id", "variants"),
                          ("last_element_history_id", "element_param_history"),
                          ("last_note_id", "notes")):
        marks[column] = conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0]
    new = {"read_at": clock.now(), **marks}
    conn.execute(
        "INSERT INTO context_reads (entity_type, entity_id, read_at, last_delta_id, last_variant_id, "
        "last_element_history_id, last_note_id) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(entity_type, entity_id) DO UPDATE SET read_at = excluded.read_at, "
        "last_delta_id = excluded.last_delta_id, last_variant_id = excluded.last_variant_id, "
        "last_element_history_id = excluded.last_element_history_id, last_note_id = excluded.last_note_id",
        (entity_type, entity_id, new["read_at"], marks["last_delta_id"], marks["last_variant_id"],
         marks["last_element_history_id"], marks["last_note_id"]))
    conn.commit()
    conn.close()
    return new


def board_deltas_since(after_id: int, upto_id: int, entity_type: str | None = None, entity_id: int | None = None,
                       db_path=None) -> list[dict]:
    """Board deltas with id in (after_id, upto_id], oldest first, each with entity_name. One entity, or all when none given."""
    assert 0 <= after_id <= upto_id, f"bad id window: {after_id}..{upto_id}"
    assert (entity_type is None) == (entity_id is None), "give both entity_type and entity_id, or neither"
    conn = get_db(db_path)
    params: list = [after_id, upto_id, *BOARD_DELTA_TYPES]
    sql = f"SELECT * FROM deltas WHERE id > ? AND id <= ? AND type IN ({_BOARD_MARKS})"
    if entity_type is not None:
        sql += " AND entity_type = ? AND entity_id = ?"
        params += [entity_type, entity_id]
    rows = [row_to_dict(r) for r in conn.execute(sql + " ORDER BY id", params).fetchall()]
    for row in rows:
        found = conn.execute(f"SELECT name FROM {TABLE[row['entity_type']]} WHERE id = ?",
                             (row["entity_id"],)).fetchone()
        row["entity_name"] = None if found is None else found["name"]
    conn.close()
    return rows


def variants_added_since(after_id: int, upto_id: int, entity_type: str | None = None, entity_id: int | None = None,
                         db_path=None) -> list[dict]:
    """Variants with id in (after_id, upto_id], oldest first: {id, file, label, entity_type, entity_id, created_at}."""
    assert 0 <= after_id <= upto_id, f"bad id window: {after_id}..{upto_id}"
    assert (entity_type is None) == (entity_id is None), "give both entity_type and entity_id, or neither"
    assert entity_type is None or entity_type in FK_COLUMN, f"entity has no variants: {entity_type!r}"
    conn = get_db(db_path)
    sql = "SELECT * FROM variants WHERE id > ? AND id <= ?"
    params: list = [after_id, upto_id]
    if entity_type is not None:
        sql += f" AND {FK_COLUMN[entity_type]} = ?"
        params.append(entity_id)
    found = conn.execute(sql + " ORDER BY id", params).fetchall()
    conn.close()
    added = []
    for row in found:
        kind = "screen" if row["screen_id"] is not None else "component"
        added.append({"id": row["id"], "file": row["file"], "label": row["label"], "entity_type": kind,
                      "entity_id": row[FK_COLUMN[kind]], "created_at": row["created_at"]})
    return added


def element_edits_since(after_id: int, upto_id: int, entity_type: str | None = None, entity_id: int | None = None,
                        db_path=None) -> list[dict]:
    """Param values set by hand (source 'set') with history id in (after_id, upto_id], oldest first: {key, name, value, created_at}.

    With an entity, only elements that entity uses (element_usage).
    """
    assert 0 <= after_id <= upto_id, f"bad id window: {after_id}..{upto_id}"
    assert (entity_type is None) == (entity_id is None), "give both entity_type and entity_id, or neither"
    sql = ("SELECT e.key AS key, h.name AS name, h.value AS value, h.created_at AS created_at "
           "FROM element_param_history h JOIN elements e ON e.id = h.element_id "
           "WHERE h.source = 'set' AND h.id > ? AND h.id <= ?")
    params: list = [after_id, upto_id]
    if entity_type is not None:
        sql += " AND h.element_id IN (SELECT element_id FROM element_usage WHERE host_type = ? AND host_id = ?)"
        params += [entity_type, entity_id]
    conn = get_db(db_path)
    rows = [row_to_dict(r) for r in conn.execute(sql + " ORDER BY h.id", params).fetchall()]
    conn.close()
    return rows

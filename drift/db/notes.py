"""db/notes.py — design notes: free-form review and handoff notes (approval conditions live in db/conditions.py)."""

from drift import clock
from drift.db import get_db, row_to_dict
from drift.db.entities import ENTITY_TYPES, FK_COLUMN, TABLE

NOTE_KINDS = ("review", "handoff")
NOTE_AUTHORS = ("user", "claude")
BODY_CHARS_MAX = 2000

_SELECT = ("SELECT n.*, v.label AS variant_label FROM notes n "
           "LEFT JOIN variants v ON v.id = n.variant_id")


def add_note(entity_type: str, entity_id: int, body: str, kind: str, author: str,
             variant_id: int | None = None, db_path=None, conn=None) -> dict:
    """Insert a note and return it. ValueError on a missing entity, a bad body or a bad variant tag.

    Allowed at every status, finalised included. conn: join the caller's open transaction; the
    caller commits, nothing is closed here.
    """
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"
    assert kind in NOTE_KINDS, f"Invalid note kind: {kind!r}"
    assert author in NOTE_AUTHORS, f"Invalid note author: {author!r}"
    assert variant_id is None or (isinstance(variant_id, int) and variant_id > 0), \
        f"variant_id must be positive int or None: {variant_id!r}"
    assert isinstance(body, str), "body must be a string"

    text = body.strip()
    if not text:
        raise ValueError("note must not be empty.")
    if len(text) > BODY_CHARS_MAX:
        raise ValueError(f"note is too long ({len(text)} chars, max {BODY_CHARS_MAX}).")

    own_conn = conn is None
    if own_conn:
        conn = get_db(db_path)
    try:
        if conn.execute(f"SELECT 1 FROM {TABLE[entity_type]} WHERE id = ?", (entity_id,)).fetchone() is None:
            raise ValueError(f"{entity_type.capitalize()} {entity_id} not found.")
        if variant_id is not None:
            _assert_variant_of(conn, entity_type, entity_id, variant_id)
        cursor = conn.execute(
            "INSERT INTO notes (entity_type, entity_id, variant_id, kind, author, body, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (entity_type, entity_id, variant_id, kind, author, text, clock.now()))
        note_id = cursor.lastrowid
        assert note_id is not None, "INSERT into notes returned no rowid"
        if own_conn:
            conn.commit()
        row = conn.execute(f"{_SELECT} WHERE n.id = ?", (note_id,)).fetchone()
        assert row is not None, f"Newly created note {note_id} not found"
        return row_to_dict(row)
    finally:
        if own_conn:
            conn.close()


def _assert_variant_of(conn, entity_type: str, entity_id: int, variant_id: int) -> None:
    """ValueError when the variant is not one of this entity's variants (a flow has none)."""
    if entity_type not in FK_COLUMN:
        raise ValueError(f"{entity_type.capitalize()}s have no variants to tag.")
    found = conn.execute(f"SELECT 1 FROM variants WHERE id = ? AND {FK_COLUMN[entity_type]} = ?",
                         (variant_id, entity_id)).fetchone()
    if found is None:
        raise ValueError(f"Variant {variant_id} is not a variant of {entity_type} {entity_id}.")


def set_resolved(note_id: int, resolved: bool, by: str, db_path=None) -> dict | None:
    """Resolve or reopen a note. None when missing. Re-resolving keeps the first stamp."""
    assert isinstance(note_id, int) and note_id > 0, f"note_id must be positive int: {note_id!r}"
    assert by in NOTE_AUTHORS, f"Invalid resolver: {by!r}"
    conn = get_db(db_path)
    try:
        row = conn.execute("SELECT resolved_at FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            return None
        if not resolved:
            conn.execute("UPDATE notes SET resolved_at = NULL, resolved_by = NULL WHERE id = ?", (note_id,))
        elif row["resolved_at"] is None:
            conn.execute("UPDATE notes SET resolved_at = ?, resolved_by = ? WHERE id = ?",
                         (clock.now(), by, note_id))
        conn.commit()
        return row_to_dict(conn.execute(f"{_SELECT} WHERE n.id = ?", (note_id,)).fetchone())
    finally:
        conn.close()


def list_notes(entity_type: str, entity_id: int, db_path=None) -> list[dict]:
    """Notes of one entity, oldest first."""
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"
    conn = get_db(db_path)
    try:
        rows = conn.execute(f"{_SELECT} WHERE n.entity_type = ? AND n.entity_id = ? ORDER BY n.id",
                            (entity_type, entity_id)).fetchall()
        return [row_to_dict(r) for r in rows]
    finally:
        conn.close()


def _with_names(conn, sql: str, params: list, entity_type, entity_id) -> list[dict]:
    if entity_type is not None:
        sql += " AND n.entity_type = ? AND n.entity_id = ?"
        params += [entity_type, entity_id]
    rows = [row_to_dict(r) for r in conn.execute(sql + " ORDER BY n.id", params).fetchall()]
    for row in rows:
        found = conn.execute(f"SELECT name FROM {TABLE[row['entity_type']]} WHERE id = ?",
                             (row["entity_id"],)).fetchone()
        row["entity_name"] = None if found is None else found["name"]
    return rows


def notes_added_since(after_id: int, upto_id: int, entity_type: str | None = None,
                      entity_id: int | None = None, db_path=None) -> list[dict]:
    """Notes the user wrote with id in (after_id, upto_id], oldest first, each with entity_name."""
    assert 0 <= after_id <= upto_id, f"bad id window: {after_id}..{upto_id}"
    assert (entity_type is None) == (entity_id is None), "give both entity_type and entity_id, or neither"
    conn = get_db(db_path)
    try:
        return _with_names(conn, f"{_SELECT} WHERE n.author = 'user' AND n.id > ? AND n.id <= ?",
                           [after_id, upto_id], entity_type, entity_id)
    finally:
        conn.close()


def notes_resolved_since(read_at: str, entity_type: str | None = None, entity_id: int | None = None,
                         db_path=None) -> list[dict]:
    """Notes the user resolved after read_at, oldest first, each with entity_name."""
    assert isinstance(read_at, str) and read_at, "read_at must be a timestamp"
    assert (entity_type is None) == (entity_id is None), "give both entity_type and entity_id, or neither"
    conn = get_db(db_path)
    try:
        return _with_names(conn, f"{_SELECT} WHERE n.resolved_by = 'user' AND n.resolved_at > ?",
                           [read_at], entity_type, entity_id)
    finally:
        conn.close()

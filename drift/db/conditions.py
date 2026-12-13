"""
db/conditions.py — approval conditions: what an approval does not cover yet ("mobile TBD").

Leaf module: entities.py imports it, never the reverse. Owns all SQL on `approval_conditions`.
A condition row is {id, entity_type, entity_id, text, status, note, created_at, closed_at}.
"""

from drift import clock
from drift.db import get_db, row_to_dict

ENTITY_TYPES = ("screen", "component", "flow")
CLOSE_STATUSES = ("resolved", "waived")

_BAD_LIST = "conditions must be a list of strings"
_BAD_TEXT = "Condition text must not be empty."


def check_texts(texts) -> list[str]:
    """Texts with whitespace runs (newlines included) collapsed to one space, so every rendering
    stays on one line. ValueError unless a list of strings, each non-empty after that."""
    if not isinstance(texts, list):
        raise ValueError(_BAD_LIST)
    cleaned = []
    for text in texts:
        if not isinstance(text, str):
            raise ValueError(_BAD_LIST)
        normal = " ".join(text.split())
        if not normal:
            raise ValueError(_BAD_TEXT)
        cleaned.append(normal)
    return cleaned


def add_in(conn, entity_type: str, entity_id: int, texts: list[str]) -> list[dict]:
    """Insert one open row per text on the caller's transaction; the caller commits.

    A text equal (trimmed, case-insensitive) to an open condition of the entity, or to an earlier
    text in the same call, is skipped, so re-running the same approve command adds nothing.
    Returns the rows actually added.
    """
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"
    seen = {c["text"].strip().lower() for c in list_in(conn, entity_type, entity_id) if c["status"] == "open"}
    added = []
    for text in texts:
        key = text.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        cursor = conn.execute(
            "INSERT INTO approval_conditions (entity_type, entity_id, text, created_at) VALUES (?, ?, ?, ?)",
            (entity_type, entity_id, text.strip(), clock.now()),
        )
        row = conn.execute("SELECT * FROM approval_conditions WHERE id = ?", (cursor.lastrowid,)).fetchone()
        added.append(row_to_dict(row))
    return added


def list_in(conn, entity_type: str, entity_id: int) -> list[dict]:
    """Every condition of the entity: open first, then closed; by id within each."""
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    rows = conn.execute(
        "SELECT * FROM approval_conditions WHERE entity_type = ? AND entity_id = ? "
        "ORDER BY status != 'open', id",
        (entity_type, entity_id),
    ).fetchall()
    return [row_to_dict(r) for r in rows]


def finalise_blocker(conn, entity_type: str, entity_id: int) -> str | None:
    """None when no condition is open; else the refusal message."""
    open_rows = [c for c in list_in(conn, entity_type, entity_id) if c["status"] == "open"]
    if not open_rows:
        return None
    listed = "; ".join(f"#{c['id']} {c['text']}" for c in open_rows)
    count = len(open_rows)
    noun, pronoun = ("condition", "it") if count == 1 else ("conditions", "them")
    return (f"{entity_type.capitalize()} {entity_id} has {count} open {noun}: {listed}. "
            f"Resolve or waive {pronoun} before marking it finalised.")


def delete_in(conn, entity_type: str, entity_id: int) -> None:
    """Remove the entity's conditions (entity delete). The caller commits."""
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    conn.execute("DELETE FROM approval_conditions WHERE entity_type = ? AND entity_id = ?", (entity_type, entity_id))


def get_condition(condition_id: int, db_path=None) -> dict | None:
    assert isinstance(condition_id, int) and condition_id > 0, f"condition_id must be positive int: {condition_id!r}"
    conn = get_db(db_path)
    try:
        row = conn.execute("SELECT * FROM approval_conditions WHERE id = ?", (condition_id,)).fetchone()
    finally:
        conn.close()
    return None if row is None else row_to_dict(row)


def close_condition(condition_id: int, status: str, note: str | None = None, db_path=None) -> dict:
    """Set status (resolved|waived), note (stripped, '' -> None), closed_at = now.

    ValueError: "Condition N not found." / "Condition N is already <status>."
    """
    assert status in CLOSE_STATUSES, f"status must be one of {CLOSE_STATUSES}: {status!r}"
    assert isinstance(condition_id, int) and condition_id > 0, f"condition_id must be positive int: {condition_id!r}"
    cleaned_note = (note or "").strip() or None
    conn = get_db(db_path)
    try:
        row = conn.execute("SELECT * FROM approval_conditions WHERE id = ?", (condition_id,)).fetchone()
        if row is None:
            raise ValueError(f"Condition {condition_id} not found.")
        if row["status"] != "open":
            raise ValueError(f"Condition {condition_id} is already {row['status']}.")
        conn.execute(
            "UPDATE approval_conditions SET status = ?, note = ?, closed_at = ? WHERE id = ?",
            (status, cleaned_note, clock.now(), condition_id),
        )
        conn.commit()
        closed = conn.execute("SELECT * FROM approval_conditions WHERE id = ?", (condition_id,)).fetchone()
    finally:
        conn.close()
    return row_to_dict(closed)

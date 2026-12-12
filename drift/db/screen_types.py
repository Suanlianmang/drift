"""
db/screen_types.py — named viewport sizes for screen variants.

Every screen variant references exactly one screen type by id, so renaming or
resizing a type keeps its variants attached.
"""

import sqlite3

from drift.analysis.screen_types import SIZE_ERROR, SIZE_MAX, check_name
from drift.db import get_db, row_to_dict


def _check_size(width: int, height: int) -> None:
    assert isinstance(width, int) and isinstance(height, int), "width and height must be int"
    if not (1 <= width <= SIZE_MAX and 1 <= height <= SIZE_MAX):
        raise ValueError(SIZE_ERROR)


def _fetch(conn: sqlite3.Connection, name: str) -> dict | None:
    row = conn.execute("SELECT * FROM screen_types WHERE name = ?", (name,)).fetchone()
    return None if row is None else row_to_dict(row)


def _not_found(name: str) -> ValueError:
    return ValueError(f"screen type '{name}' not found.")


def _taken(name: str) -> ValueError:
    return ValueError(f"screen type '{name}' already exists.")


def add(name: str, width: int, height: int, db_path=None) -> dict:
    """Create a screen type. ValueError on a bad or taken name or a size out of range."""
    check_name(name)
    _check_size(width, height)
    conn = get_db(db_path)
    try:
        if _fetch(conn, name) is not None:
            raise _taken(name)
        conn.execute("INSERT INTO screen_types (name, width, height) VALUES (?, ?, ?)", (name, width, height))
        conn.commit()
        added = _fetch(conn, name)
    finally:
        conn.close()
    assert added is not None, f"screen type {name!r} missing after insert"
    return added


def list_types(db_path=None) -> list[dict]:
    """Every screen type ordered by id, each with "variants": how many variants use it."""
    conn = get_db(db_path)
    try:
        rows = conn.execute(
            "SELECT t.*, (SELECT COUNT(*) FROM variants v WHERE v.screen_type_id = t.id) AS variants "
            "FROM screen_types t ORDER BY t.id"
        ).fetchall()
    finally:
        conn.close()
    return [row_to_dict(r) for r in rows]


def get_by_name(name: str, db_path=None) -> dict | None:
    conn = get_db(db_path)
    try:
        return _fetch(conn, name)
    finally:
        conn.close()


def get_by_id(type_id: int, db_path=None) -> dict | None:
    conn = get_db(db_path)
    try:
        row = conn.execute("SELECT * FROM screen_types WHERE id = ?", (type_id,)).fetchone()
    finally:
        conn.close()
    return None if row is None else row_to_dict(row)


def edit(name: str, new_name: str | None = None, size: tuple[int, int] | None = None, db_path=None) -> dict:
    """Rename and/or resize a type; its variants stay attached (they hold its id)."""
    assert new_name is not None or size is not None, "give new_name or size"
    if new_name is not None:
        check_name(new_name)
    if size is not None:
        _check_size(*size)
    conn = get_db(db_path)
    try:
        current = _fetch(conn, name)
        if current is None:
            raise _not_found(name)
        if new_name is not None and new_name != name and _fetch(conn, new_name) is not None:
            raise _taken(new_name)
        final_name = new_name if new_name is not None else name
        width, height = size if size is not None else (current["width"], current["height"])
        conn.execute(
            "UPDATE screen_types SET name = ?, width = ?, height = ? WHERE id = ?",
            (final_name, width, height, current["id"]),
        )
        conn.commit()
        updated = _fetch(conn, final_name)
    finally:
        conn.close()
    assert updated is not None, f"screen type {final_name!r} missing after update"
    return updated


def remove(name: str, db_path=None) -> dict:
    """Delete a type unless variants use it or it is the last one."""
    conn = get_db(db_path)
    try:
        current = _fetch(conn, name)
        if current is None:
            raise _not_found(name)
        used = conn.execute("SELECT COUNT(*) FROM variants WHERE screen_type_id = ?", (current["id"],)).fetchone()[0]
        if used > 0:
            return {"removed": False, "variants": used}
        total = conn.execute("SELECT COUNT(*) FROM screen_types").fetchone()[0]
        if total == 1:
            return {"removed": False, "variants": 0, "last": True}
        conn.execute("DELETE FROM screen_types WHERE id = ?", (current["id"],))
        conn.commit()
    finally:
        conn.close()
    return {"removed": True, "variants": 0}


def resolve(name: str | None, db_path=None) -> int:
    """The id of the named type; with no name, the id of the project's only type."""
    if name is not None:
        found = get_by_name(name, db_path)
        if found is None:
            raise _not_found(name)
        return found["id"]
    conn = get_db(db_path)
    try:
        rows = conn.execute("SELECT id, name FROM screen_types ORDER BY id").fetchall()
    finally:
        conn.close()
    if len(rows) == 1:
        return rows[0]["id"]
    names = ", ".join(r["name"] for r in rows)
    raise ValueError(f"this project has {len(rows)} screen types ({names}); pass a screen type.")


def clear_na_in(conn: sqlite3.Connection, screen_id: int, screen_type_id: int) -> bool:
    """Drop the N/A mark of a screen for a type; no commit. True when a mark was there."""
    assert isinstance(screen_id, int) and isinstance(screen_type_id, int), "ids must be int"
    cursor = conn.execute(
        "DELETE FROM screen_type_na WHERE screen_id = ? AND screen_type_id = ?", (screen_id, screen_type_id)
    )
    return cursor.rowcount > 0


def na_type_ids_in(conn: sqlite3.Connection, screen_id: int) -> set[int]:
    """The ids of the screen types this screen is marked N/A for."""
    assert isinstance(screen_id, int), "screen_id must be int"
    rows = conn.execute("SELECT screen_type_id FROM screen_type_na WHERE screen_id = ?", (screen_id,)).fetchall()
    return {r["screen_type_id"] for r in rows}


def set_na(screen_id: int, name: str, db_path=None) -> dict:
    """Mark a screen N/A for a type. ValueError when the screen or type is missing or the screen has a variant of that type."""
    assert isinstance(screen_id, int) and screen_id > 0, "screen_id must be a positive int"
    conn = get_db(db_path)
    try:
        current = _fetch(conn, name)
        if current is None:
            raise _not_found(name)
        if conn.execute("SELECT 1 FROM screens WHERE id = ?", (screen_id,)).fetchone() is None:
            raise ValueError(f"Screen {screen_id} not found.")
        used = conn.execute(
            "SELECT COUNT(*) FROM variants WHERE screen_id = ? AND screen_type_id = ?", (screen_id, current["id"])
        ).fetchone()[0]
        if used > 0:
            raise ValueError(f"screen #{screen_id} already has {used} {name} variant(s); remove them before marking N/A.")
        conn.execute(
            "INSERT OR IGNORE INTO screen_type_na (screen_id, screen_type_id) VALUES (?, ?)", (screen_id, current["id"])
        )
        conn.commit()
    finally:
        conn.close()
    return {"screen_id": screen_id, "screen_type": name, "na": True}


def clear_na(screen_id: int, name: str, db_path=None) -> dict:
    """Remove a screen's N/A mark for a type. ValueError when the screen or type is missing or there was no mark."""
    assert isinstance(screen_id, int) and screen_id > 0, "screen_id must be a positive int"
    conn = get_db(db_path)
    try:
        current = _fetch(conn, name)
        if current is None:
            raise _not_found(name)
        if conn.execute("SELECT 1 FROM screens WHERE id = ?", (screen_id,)).fetchone() is None:
            raise ValueError(f"Screen {screen_id} not found.")
        if not clear_na_in(conn, screen_id, current["id"]):
            raise ValueError(f"screen #{screen_id} is not marked N/A for {name}.")
        conn.commit()
    finally:
        conn.close()
    return {"screen_id": screen_id, "screen_type": name, "na": False}

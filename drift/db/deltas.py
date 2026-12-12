"""db/deltas.py — the iteration log: what changed, why, and what happened."""

from drift.db import get_db, row_to_dict
from drift.db.entities import ENTITY_TYPES, assert_open

VALID_DELTA_TYPES = {"layout", "copy", "color", "spacing", "interaction", "other"}
VALID_OUTCOME_TYPES = {"accepted", "rejected", "revised"}


def add_delta(entity_type: str, entity_id: int, type: str, target: str | None = None,
              from_val: str | None = None, to_val: str | None = None, reason: str | None = None,
              variant_id: int | None = None, outcome_type: str | None = None, db_path=None) -> dict:
    """Insert a new delta and return it as a dict."""
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"
    assert type in VALID_DELTA_TYPES, f"Invalid delta type: {type!r}"
    assert variant_id is None or (isinstance(variant_id, int) and variant_id > 0), \
        f"variant_id must be positive int or None: {variant_id!r}"
    assert outcome_type is None or outcome_type in VALID_OUTCOME_TYPES, \
        f"outcome_type must be one of {sorted(VALID_OUTCOME_TYPES)} or None: {outcome_type!r}"

    conn = get_db(db_path)
    try:
        assert_open(conn, entity_type, entity_id)
    except ValueError:
        conn.close()
        raise
    cursor = conn.execute(
        """
        INSERT INTO deltas (entity_type, entity_id, variant_id, type, target, from_val, to_val, reason, outcome_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (entity_type, entity_id, variant_id, type, target, from_val, to_val, reason, outcome_type),
    )
    delta_id = cursor.lastrowid
    assert delta_id is not None, "INSERT into deltas returned no rowid"
    conn.commit()

    row = conn.execute("SELECT * FROM deltas WHERE id = ?", (delta_id,)).fetchone()
    conn.close()
    assert row is not None, f"Newly created delta {delta_id} not found"
    return row_to_dict(row)


def list_deltas(entity_type: str, entity_id: int, limit: int | None = None, db_path=None) -> list[dict]:
    """Return deltas for an entity, newest first. Optionally limit count."""
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"

    sql = "SELECT * FROM deltas WHERE entity_type = ? AND entity_id = ? ORDER BY created_at DESC, id DESC"
    conn = get_db(db_path)
    if limit is not None:
        assert isinstance(limit, int) and limit > 0, f"limit must be positive int: {limit!r}"
        rows = conn.execute(sql + " LIMIT ?", (entity_type, entity_id, limit)).fetchall()
    else:
        rows = conn.execute(sql, (entity_type, entity_id)).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def list_recent_outcome_deltas(outcome_type: str, days: int, limit: int, db_path=None) -> list[dict]:
    """Return deltas with the given outcome_type created within the last N days, newest first."""
    assert outcome_type in VALID_OUTCOME_TYPES, f"Invalid outcome_type: {outcome_type!r}"
    assert isinstance(days, int) and days > 0, f"days must be positive int: {days!r}"
    assert isinstance(limit, int) and limit > 0, f"limit must be positive int: {limit!r}"

    conn = get_db(db_path)
    rows = conn.execute(
        """
        SELECT * FROM deltas
        WHERE outcome_type = ? AND created_at >= datetime('now', ? || ' days')
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        (outcome_type, f"-{days}", limit),
    ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def update_delta_outcome(delta_id: int, outcome_type: str, db_path=None) -> dict | None:
    """Set outcome_type on a delta. Returns updated delta or None if not found.

    Writes the same column add_delta / log --outcome writes — deltas has a
    single outcome column (outcome_type), so a delta shows one outcome
    regardless of which command wrote it.
    """
    assert isinstance(delta_id, int) and delta_id > 0, f"delta_id must be positive int: {delta_id!r}"
    if outcome_type not in VALID_OUTCOME_TYPES:
        raise ValueError(f"outcome_type must be one of {sorted(VALID_OUTCOME_TYPES)}: {outcome_type!r}")

    conn = get_db(db_path)
    cursor = conn.execute("UPDATE deltas SET outcome_type = ? WHERE id = ?", (outcome_type, delta_id))
    if cursor.rowcount == 0:
        conn.close()
        return None
    conn.commit()
    row = conn.execute("SELECT * FROM deltas WHERE id = ?", (delta_id,)).fetchone()
    conn.close()
    return row_to_dict(row)


def list_deltas_since(days: int, db_path=None) -> list[dict]:
    """Return all deltas from the last N days, newest first (used by rule promotion, P8)."""
    assert isinstance(days, int) and days > 0, f"days must be positive int: {days!r}"
    conn = get_db(db_path)
    rows = conn.execute(
        "SELECT * FROM deltas WHERE created_at >= datetime('now', ? || ' days') ORDER BY created_at DESC",
        (f"-{days}",),
    ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]

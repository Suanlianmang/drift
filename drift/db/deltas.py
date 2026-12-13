"""db/deltas.py — the iteration log: what changed, why, and what happened."""

from drift.db import get_db, row_to_dict
from drift.db.entities import ENTITY_TYPES, TABLE, assert_open

# The last four are written by the board only (server/api.py): the user's verdict on a variant,
# which variant they chose, and a status or needs-review change.
VALID_DELTA_TYPES = {"layout", "copy", "color", "spacing", "interaction", "other",
                     "verdict", "chosen", "status", "review"}
BOARD_DELTA_TYPES = ("verdict", "chosen", "status", "review")
VALID_OUTCOME_TYPES = {"accepted", "rejected", "revised"}


def add_delta(entity_type: str, entity_id: int, type: str, target: str | None = None,
              from_val: str | None = None, to_val: str | None = None, reason: str | None = None,
              variant_id: int | None = None, outcome_type: str | None = None, db_path=None,
              allow_finalised: bool = False, conn=None) -> dict:
    """Insert a new delta and return it as a dict. ValueError when the entity is missing or finalised.

    allow_finalised: board status changes into or out of finalised must still log (the entity
    must exist). conn: join the caller's open transaction; the caller commits, nothing is closed here.
    """
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"
    assert type in VALID_DELTA_TYPES, f"Invalid delta type: {type!r}"
    assert variant_id is None or (isinstance(variant_id, int) and variant_id > 0), \
        f"variant_id must be positive int or None: {variant_id!r}"
    assert outcome_type is None or outcome_type in VALID_OUTCOME_TYPES, \
        f"outcome_type must be one of {sorted(VALID_OUTCOME_TYPES)} or None: {outcome_type!r}"

    own_conn = conn is None
    if own_conn:
        conn = get_db(db_path)
    try:
        if allow_finalised:
            if conn.execute(f"SELECT 1 FROM {TABLE[entity_type]} WHERE id = ?", (entity_id,)).fetchone() is None:
                raise ValueError(f"{entity_type.capitalize()} {entity_id} not found.")
        else:
            assert_open(conn, entity_type, entity_id)
        cursor = conn.execute(
            """
            INSERT INTO deltas (entity_type, entity_id, variant_id, type, target, from_val, to_val, reason, outcome_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (entity_type, entity_id, variant_id, type, target, from_val, to_val, reason, outcome_type),
        )
        delta_id = cursor.lastrowid
        assert delta_id is not None, "INSERT into deltas returned no rowid"
        if own_conn:
            conn.commit()
        row = conn.execute("SELECT * FROM deltas WHERE id = ?", (delta_id,)).fetchone()
        assert row is not None, f"Newly created delta {delta_id} not found"
        return row_to_dict(row)
    finally:
        if own_conn:
            conn.close()


def list_deltas(entity_type: str, entity_id: int, limit: int | None = None, exclude_types: tuple[str, ...] = (),
                db_path=None) -> list[dict]:
    """Return deltas for an entity, newest first. Optionally limit count and leave some types out."""
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"
    assert all(t in VALID_DELTA_TYPES for t in exclude_types), f"Invalid exclude_types: {exclude_types!r}"

    sql = "SELECT * FROM deltas WHERE entity_type = ? AND entity_id = ?"
    params: list = [entity_type, entity_id]
    if exclude_types:
        sql += f" AND type NOT IN ({', '.join('?' * len(exclude_types))})"
        params += list(exclude_types)
    sql += " ORDER BY created_at DESC, id DESC"
    if limit is not None:
        assert isinstance(limit, int) and limit > 0, f"limit must be positive int: {limit!r}"
        sql += " LIMIT ?"
        params.append(limit)
    conn = get_db(db_path)
    rows = conn.execute(sql, params).fetchall()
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

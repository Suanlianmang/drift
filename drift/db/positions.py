"""
db/positions.py — where each variant frame sits on its entity's board.

Positions are lane-relative world px, keyed (entity_type, variant_id). Rows are
deleted with their variant by triggers (see schema.sql). Reads ride along on
entities._fetch_variants as each variant's "pos".
"""

import math
from typing import Sequence

from drift.db import get_db
from drift.db.entities import FK_COLUMN, TABLE, VARIANT_TABLE

ENTITY_TYPES = ("screen", "component")


def _assert_args(entity_type: str, entity_id: int) -> None:
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    assert isinstance(entity_id, int) and not isinstance(entity_id, bool), f"entity_id must be int: {entity_id!r}"
    assert entity_id > 0, f"entity_id must be positive: {entity_id}"


def _is_finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _clear(conn, entity_type: str, entity_id: int) -> None:
    conn.execute(
        f"DELETE FROM board_positions WHERE entity_type = ? AND variant_id IN "
        f"(SELECT id FROM {VARIANT_TABLE[entity_type]} WHERE {FK_COLUMN[entity_type]} = ?)",
        (entity_type, entity_id),
    )


def _begin(conn, entity_type: str, entity_id: int) -> bool:
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute(f"SELECT 1 FROM {TABLE[entity_type]} WHERE id = ?", (entity_id,)).fetchone()
    return row is not None


def save_positions(entity_type: str, entity_id: int,
                   positions: Sequence[tuple[int, float, float]], db_path=None) -> bool:
    """Replace the entity's whole position set in one transaction. False if no such entity."""
    _assert_args(entity_type, entity_id)
    conn = get_db(db_path)
    conn.isolation_level = None
    try:
        if not _begin(conn, entity_type, entity_id):
            conn.execute("ROLLBACK")
            return False
        own = {r["id"] for r in conn.execute(
            f"SELECT id FROM {VARIANT_TABLE[entity_type]} WHERE {FK_COLUMN[entity_type]} = ?", (entity_id,))}
        seen: set[int] = set()
        for variant_id, x, y in positions:
            if not (_is_finite(x) and _is_finite(y)):
                raise ValueError("x and y must be finite numbers")
            if variant_id in seen:
                raise ValueError(f"duplicate variant_id {variant_id}")
            if variant_id not in own:
                raise ValueError(f"variant {variant_id} is not a {entity_type} of {entity_id}")
            seen.add(variant_id)
        _clear(conn, entity_type, entity_id)
        conn.executemany(
            "INSERT INTO board_positions (entity_type, variant_id, x, y) VALUES (?, ?, ?, ?)",
            [(entity_type, v, float(x), float(y)) for v, x, y in positions],
        )
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def clear_positions(entity_type: str, entity_id: int, db_path=None) -> bool:
    """Drop every saved position of the entity. False if no such entity."""
    _assert_args(entity_type, entity_id)
    conn = get_db(db_path)
    conn.isolation_level = None
    try:
        if not _begin(conn, entity_type, entity_id):
            conn.execute("ROLLBACK")
            return False
        _clear(conn, entity_type, entity_id)
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

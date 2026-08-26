"""
db/colors.py — color_refs / color_combos / color_combo_members.

Loaded once from drift/data/colors.json at init so it is joinable in SQL;
no runtime fetch, no new dependency.
"""

import json
import sqlite3
from pathlib import Path

from drift.db import get_db, row_to_dict

_COLORS_JSON = Path(__file__).resolve().parent.parent / "data" / "colors.json"


def load_default_colors(conn: sqlite3.Connection) -> None:
    """Idempotently load drift/data/colors.json into color_refs/combos/members."""
    already_loaded = conn.execute("SELECT 1 FROM color_combos LIMIT 1").fetchone()
    if already_loaded is not None:
        return

    assert _COLORS_JSON.exists(), f"colors.json not found at {_COLORS_JSON!r}"
    data = json.loads(_COLORS_JSON.read_text(encoding="utf-8"))
    combos = data.get("combos", [])
    assert isinstance(combos, list), "colors.json 'combos' must be a list"

    for combo in combos:
        name = combo["name"]
        hex_colors = combo["colors"]
        assert hex_colors, f"combo {name!r} has no colors"

        cursor = conn.execute("INSERT INTO color_combos (name) VALUES (?)", (name,))
        combo_id = cursor.lastrowid
        assert combo_id is not None, "INSERT into color_combos returned no rowid"

        for position, hex_value in enumerate(hex_colors):
            row = conn.execute("SELECT id FROM color_refs WHERE hex = ?", (hex_value,)).fetchone()
            if row is None:
                cursor2 = conn.execute("INSERT INTO color_refs (hex, name) VALUES (?, ?)", (hex_value, None))
                color_ref_id = cursor2.lastrowid
            else:
                color_ref_id = row["id"]
            conn.execute(
                "INSERT OR IGNORE INTO color_combo_members (combo_id, color_ref_id, position) VALUES (?, ?, ?)",
                (combo_id, color_ref_id, position),
            )


def list_combos(db_path=None, limit: int | None = None) -> list[dict]:
    """Return every combo with its member hex colors, in defined order."""
    conn = get_db(db_path)
    combo_rows = conn.execute("SELECT * FROM color_combos ORDER BY id").fetchall()
    if limit is not None:
        assert isinstance(limit, int) and limit > 0, f"limit must be positive int: {limit!r}"
        combo_rows = combo_rows[:limit]

    result = []
    for combo_row in combo_rows:
        combo = row_to_dict(combo_row)
        member_rows = conn.execute(
            """
            SELECT cr.hex, cr.name
            FROM color_combo_members ccm
            JOIN color_refs cr ON cr.id = ccm.color_ref_id
            WHERE ccm.combo_id = ?
            ORDER BY ccm.position
            """,
            (combo["id"],),
        ).fetchall()
        combo["colors"] = [row_to_dict(r) for r in member_rows]
        result.append(combo)
    conn.close()
    return result


def get_combo(combo_id: int, db_path=None) -> dict | None:
    """Return one combo with its member hex colors, or None."""
    assert isinstance(combo_id, int) and combo_id > 0, f"combo_id must be positive int: {combo_id!r}"
    for combo in list_combos(db_path):
        if combo["id"] == combo_id:
            return combo
    return None


def all_ref_hexes(db_path=None) -> list[str]:
    """Return every distinct reference hex value (used by nearest-color lookup)."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT DISTINCT hex FROM color_refs").fetchall()
    conn.close()
    return [r["hex"] for r in rows]

"""
db/__init__.py — connection + schema init. SQL lives in this package only.

get_db() takes an explicit path so tests can pass ":memory:"; the CLI and
server pass paths.DB_PATH.
"""

import shutil
import sqlite3
from pathlib import Path

from drift import paths


def get_db(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Return a connection with Row factory, FK enforcement, and WAL mode.

    db_path defaults to paths.DB_PATH. Pass ":memory:" for tests.
    """
    if db_path is None:
        db_path = paths.DB_PATH
    assert db_path, "db_path must not be empty"

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "data" / "schema.sql"


def init_db(db_path: str | Path | None = None) -> None:
    """Create DB schema, project dirs, copy system.md template, load colors.

    db_path defaults to paths.DB_PATH (also drives directory creation via
    paths.* when db_path is the default).
    """
    from drift.db import colors as colors_db

    assert _SCHEMA_PATH.exists(), f"schema.sql not found at {_SCHEMA_PATH!r}"
    schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")

    using_default = db_path is None
    if using_default:
        paths.DRIFT_DIR.mkdir(parents=True, exist_ok=True)
        paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)

    conn = get_db(db_path)
    conn.executescript(schema_sql)
    conn.commit()
    colors_db.load_default_colors(conn)
    conn.commit()
    conn.close()

    if using_default and not paths.SYSTEM_MD_PATH.exists():
        template = Path(__file__).resolve().parent.parent / "data" / "system.md"
        assert template.exists(), f"system.md template not found at {template!r}"
        shutil.copy(template, paths.SYSTEM_MD_PATH)


def row_to_dict(row: sqlite3.Row) -> dict:
    """Convert a sqlite3.Row to a plain dict."""
    assert row is not None, "row must not be None"
    return dict(row)


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict]:
    """Convert a list of sqlite3.Row to a list of plain dicts."""
    return [row_to_dict(r) for r in rows]

"""
db/__init__.py — connection + schema init. SQL lives in this package only.
"""

import shutil
import sqlite3
from pathlib import Path

from drift import paths


def get_db(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Return a connection with Row factory, FK enforcement, and WAL mode. db_path defaults to paths.DB_PATH."""
    conn = sqlite3.connect(db_path or paths.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db() -> None:
    """Create the project dirs and DB schema (or upgrade an old DB), and copy the system.md template."""
    from drift.db import migrate

    for folder in (paths.DRIFT_DIR, paths.SCREENSHOTS_DIR, paths.DESIGN_DIR):
        folder.mkdir(parents=True, exist_ok=True)

    raw = sqlite3.connect(paths.DB_PATH, isolation_level=None)
    try:
        has_tables = raw.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone() is not None
        if not has_tables:
            migrate.create_fresh(raw)
    finally:
        raw.close()
    if has_tables:
        migrate.upgrade(paths.DB_PATH)

    if not paths.SYSTEM_MD_PATH.exists():
        template = Path(__file__).resolve().parent.parent / "data" / "system.md"
        assert template.exists(), f"system.md template not found at {template!r}"
        shutil.copy(template, paths.SYSTEM_MD_PATH)


def row_to_dict(row: sqlite3.Row) -> dict:
    """Convert a sqlite3.Row to a plain dict."""
    assert row is not None, "row must not be None"
    return dict(row)

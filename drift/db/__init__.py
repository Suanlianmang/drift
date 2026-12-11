"""
db/__init__.py — connection + schema init. SQL lives in this package only.

get_db() takes an explicit path so tests can pass ":memory:"; the CLI and
server pass paths.DB_PATH.
"""

import shutil
import sqlite3
from pathlib import Path

from drift import paths

# Every function in db/*.py opens and closes its own connection per call
# (by design — callers never hold a connection across calls). A bare
# sqlite3.connect(":memory:") gives each of those calls its own private,
# empty database, so init_db(":memory:") followed by any other call raises
# "no such table" — the schema vanished the moment init_db's connection
# closed. Routing ":memory:" through SQLite's shared-cache URI form fixes
# this without threading a connection through every function signature:
# every ":memory:" caller in this process now opens the *same* in-memory
# database. _MEMORY_URI is opened once and kept open for the process
# lifetime purely to keep the shared-cache DB alive — SQLite drops a
# shared-cache in-memory DB the moment its last connection closes, and
# every db/*.py call closes its own connection immediately after use.
_MEMORY_URI = "file::memory:?cache=shared"
_memory_keepalive: sqlite3.Connection | None = None


def get_db(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Return a connection with Row factory, FK enforcement, and WAL mode.

    db_path defaults to paths.DB_PATH. Pass ":memory:" for tests — every
    ":memory:" caller within the same process shares one database (see
    _MEMORY_URI above), so init_db(":memory:") followed by other
    ":memory:" calls sees the schema it created.
    """
    global _memory_keepalive

    if db_path is None:
        db_path = paths.DB_PATH
    assert db_path, "db_path must not be empty"

    if str(db_path) == ":memory:":
        if _memory_keepalive is None:
            _memory_keepalive = sqlite3.connect(_MEMORY_URI, uri=True)
        conn = sqlite3.connect(_MEMORY_URI, uri=True)
    else:
        conn = sqlite3.connect(db_path)

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(db_path: str | Path | None = None) -> None:
    """Create DB schema, project dirs, copy system.md template, load colors.

    db_path defaults to paths.DB_PATH (also drives directory creation via
    paths.* when db_path is the default).
    """
    from drift.db import colors as colors_db

    from drift.db import migrate

    using_default = db_path is None
    if using_default:
        paths.DRIFT_DIR.mkdir(parents=True, exist_ok=True)
        paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)

    target = db_path if db_path is not None else paths.DB_PATH
    in_memory = str(target) == ":memory:"
    if in_memory:
        get_db(":memory:").close()  # starts the keepalive so the shared DB outlives raw
    raw = sqlite3.connect(_MEMORY_URI, uri=True, isolation_level=None) if in_memory \
        else sqlite3.connect(target, isolation_level=None)
    try:
        has_tables = raw.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone() is not None
        if not has_tables:
            migrate.create_fresh(raw)
        elif in_memory:
            assert migrate.read_version(raw) == migrate.LATEST, "in-memory DB has an old schema"
    finally:
        raw.close()
    if not in_memory and has_tables:
        migrate.upgrade(Path(target))

    conn = get_db(db_path)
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

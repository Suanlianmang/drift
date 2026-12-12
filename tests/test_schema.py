"""
tests/test_schema.py — a fresh DB (schema.sql) and an upgraded one (every migration step from empty)
must have the same tables, columns, indexes and triggers.
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from drift.db import migrate


def _schema(path: Path) -> dict:
    conn = sqlite3.connect(path)
    try:
        objects = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        columns = {
            name: sorted((r[1], r[2].upper(), r[3], r[5]) for r in conn.execute(f"PRAGMA table_info({name})"))
            for kind, name in objects if kind == "table"
        }
        return {"objects": objects, "columns": columns, "version": migrate.read_version(conn)}
    finally:
        conn.close()


class FreshMatchesMigrated(unittest.TestCase):
    def test_fresh_db_schema_matches_migrated(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        migrated = root / "migrated.db"
        sqlite3.connect(migrated).close()
        migrate.upgrade(migrated)

        fresh = root / "fresh.db"
        conn = sqlite3.connect(fresh, isolation_level=None)
        migrate.create_fresh(conn)
        conn.close()

        self.assertEqual(_schema(migrated), _schema(fresh))


if __name__ == "__main__":
    unittest.main()

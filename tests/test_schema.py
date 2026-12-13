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


class UpgradeFromV14(unittest.TestCase):
    def test_v14_db_keeps_data_and_gains_context_column_and_conditions_table(self):
        # Goal: a real v14 DB upgrades to v15 without losing rows. A screen with a hypothesis is
        # inserted at v14; after upgrade it is intact, screens.context exists and is NULL,
        # approval_conditions exists and is empty, version is LATEST (15) and the backup was written.
        # Catches a migration that rebuilds/drops screens or skips the new table.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "design.db"
        sqlite3.connect(path).close()
        migrate.upgrade(path, migrate.MIGRATIONS[:14])
        conn = sqlite3.connect(path)
        conn.execute("INSERT INTO screens (name, hypothesis) VALUES ('S', 'h')")
        conn.commit()
        self.assertEqual(migrate.read_version(conn), 14)
        self.assertNotIn("context", [r[1] for r in conn.execute("PRAGMA table_info(screens)")])
        conn.close()

        result = migrate.upgrade(path)

        conn = sqlite3.connect(path)
        self.addCleanup(conn.close)
        self.assertEqual(migrate.read_version(conn), migrate.LATEST)
        self.assertEqual(migrate.LATEST, 15)
        self.assertEqual(conn.execute("SELECT name, hypothesis, context FROM screens").fetchall(),
                         [("S", "h", None)])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM approval_conditions").fetchone()[0], 0)
        self.assertTrue(result.backup.exists())


if __name__ == "__main__":
    unittest.main()

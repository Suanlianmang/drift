"""Acceptance tests for t-037: schema versioning and safe upgrades (scratch DBs only)."""

import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "schema_v0_main.sql"


def _scratch(case: unittest.TestCase) -> Path:
    d = Path(tempfile.mkdtemp(prefix="drift-upg-")).resolve()
    case.addCleanup(shutil.rmtree, d, ignore_errors=True)
    return d


def _build_v0(db: Path) -> None:
    """DB as today's main makes it: fixture schema, user_version 0, one screen + variant."""
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(FIXTURE.read_text(encoding="utf-8"))
    conn.execute("INSERT INTO screens (name) VALUES ('Home')")
    conn.execute("INSERT INTO screen_variants (screen_id, file) VALUES (1, 'a.html')")
    conn.commit()
    conn.close()


def _version(db: Path) -> int:
    conn = sqlite3.connect(db)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _shape(db: Path) -> dict:
    conn = sqlite3.connect(db)
    try:
        out = {}
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            cols = [tuple(r[1:3]) + tuple(r[3:6]) for r in conn.execute(f"PRAGMA table_info({t})")]
            idx = []
            for r in conn.execute(f"PRAGMA index_list({t})"):
                icols = tuple(c[2] for c in conn.execute(f"PRAGMA index_info({r[1]})"))
                idx.append((r[1], r[2], icols))
            fks = [tuple(r[2:]) for r in conn.execute(f"PRAGMA foreign_key_list({t})")]
            out[t] = {"columns": cols, "indexes": sorted(idx), "fks": sorted(fks)}
        return out
    finally:
        conn.close()


class SchemaUpgradeTests(unittest.TestCase):
    def test_v0_db_upgrades_keeping_rows_and_matching_fresh_schema(self):
        # Core promise: an existing user DB gains a version, loses no data, ends shaped like a new DB.
        from drift.db import migrate
        d = _scratch(self)
        old = d / "old.db"
        _build_v0(old)
        res = migrate.upgrade(old)
        self.assertEqual((res.old_version, res.new_version), (0, migrate.LATEST))
        self.assertTrue(res.backup.exists())
        self.assertEqual(_version(old), migrate.LATEST)
        conn = sqlite3.connect(old)
        self.assertEqual(conn.execute("SELECT name FROM screens").fetchall(), [("Home",)])
        self.assertEqual(conn.execute("SELECT file FROM screen_variants").fetchall(), [("a.html",)])
        conn.close()
        fresh = d / "fresh.db"
        conn = sqlite3.connect(fresh, isolation_level=None)
        migrate.create_fresh(conn)
        conn.close()
        self.assertEqual(_version(fresh), migrate.LATEST)
        self.assertEqual(_shape(old), _shape(fresh))

    def test_init_on_existing_v0_db_migrates_it(self):
        # `drift init` on an old project must upgrade (not stamp the latest version over old shape).
        from drift import paths
        from drift.db import init_db, migrate
        d = _scratch(self)
        paths.configure(d)
        _build_v0(paths.DB_PATH)
        init_db()
        self.assertEqual(_version(paths.DB_PATH), migrate.LATEST)
        conn = sqlite3.connect(paths.DB_PATH)
        self.assertEqual(conn.execute("SELECT name FROM screens").fetchall(), [("Home",)])
        conn.close()
        self.assertTrue(list(paths.DB_PATH.parent.glob("design.db.bak-v0*")))

    def test_failing_step_rolls_back_and_keeps_backup(self):
        # A broken step must leave the DB exactly as it was, name the step, and keep a backup.
        from drift.db import migrate
        d = _scratch(self)
        db = d / "x.db"
        _build_v0(db)

        def boom(conn):
            conn.execute("CREATE TABLE half_done (id INTEGER)")
            conn.execute("SELECT * FROM no_such_table")

        steps = (migrate.MIGRATIONS[0], migrate.Step(2, "boom", boom))
        before = _shape(db)
        with self.assertRaises(migrate.MigrationError) as cm:
            migrate.upgrade(db, steps)
        self.assertEqual(cm.exception.name, "boom")
        self.assertEqual(cm.exception.version, 2)
        self.assertEqual(_version(db), 0)
        self.assertEqual(_shape(db), before)
        self.assertTrue(cm.exception.backup.exists())
        self.assertIn(".bak-v0", cm.exception.backup.name)

    def test_too_new_db_is_refused_and_untouched(self):
        # A DB from a newer drift must not be modified by an older drift.
        from drift.db import migrate
        d = _scratch(self)
        db = d / "new.db"
        _build_v0(db)
        conn = sqlite3.connect(db)
        conn.execute(f"PRAGMA user_version = {migrate.LATEST + 5}")
        conn.close()
        before = db.read_bytes()
        with self.assertRaises(migrate.SchemaTooNewError):
            migrate.upgrade(db)
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(list(d.glob("*.bak*")), [])

    def test_check_runs_at_cli_entry_not_in_get_db(self):
        # Upgrade must happen once at CLI entry; get_db() stays a plain connection opener.
        from drift import paths
        from drift.cli import main
        from drift.db import get_db, migrate
        d = _scratch(self)
        paths.configure(d)
        _build_v0(paths.DB_PATH)
        get_db().close()
        self.assertEqual(_version(paths.DB_PATH), 0)
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(d)
        out = io.StringIO()
        main(["screens", "list"], out)
        self.assertEqual(_version(paths.DB_PATH), migrate.LATEST)
        self.assertIn("Upgraded", out.getvalue())


if __name__ == "__main__":
    unittest.main()

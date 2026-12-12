"""Acceptance tests for t-049 (g-012): screen types. Scratch projects only."""

import argparse
import io
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drift import paths
from drift.cli import cmd_top, main
from drift.cli.cmd_top import _cmd_screenshot
from drift.db import entities as entities_db
from drift.db import migrate
from drift.db import variants as variants_db

from tests.testutil import DriftDBTestCase

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "schema_v0_main.sql"


def _run(argv):
    """Run the CLI inside the scratch project (cwd), return (exit code, text)."""
    out = io.StringIO()
    code = main(argv, out)
    return code, out.getvalue()


class _InProject(DriftDBTestCase):
    def setUp(self):
        super().setUp()
        old = os.getcwd()
        os.chdir(self.project_dir)
        self.addCleanup(os.chdir, old)


class ScreenTypeCommandTests(_InProject):
    def test_manage_types_through_cli(self):
        # A user adds, renames, resizes and removes types; variants survive and rm protects them.
        code, text = _run(["screen-type", "list"])
        self.assertEqual(code, 0)
        self.assertIn("desktop 1280x800 (0 variants)", text)

        code, text = _run(["screen-type", "add", "mobile", "375x667"])
        self.assertEqual(code, 0)
        self.assertIn("Added screen type mobile 375x667.", text)
        code, text = _run(["screen-type", "add", "mobile", "375x667"])
        self.assertEqual(code, 1)
        self.assertIn("already exists", text)
        code, text = _run(["screen-type", "add", "Bad Name", "375x667"])
        self.assertEqual(code, 1)

        screen = entities_db.create_entity("screen", "Home")
        mobile_id = [t for t in __import__("drift.db.screen_types", fromlist=["x"]).list_types()
                     if t["name"] == "mobile"][0]["id"]
        v = variants_db.create_variant("screen", screen["id"], "a.html", screen_type_id=mobile_id)

        code, text = _run(["screen-type", "rm", "mobile"])
        self.assertEqual(code, 1)
        self.assertIn("has 1 variants", text)

        code, text = _run(["screen-type", "edit", "mobile", "--name", "desktop"])
        self.assertEqual(code, 1)  # name taken
        code, text = _run(["screen-type", "edit", "mobile", "--name", "phone", "--size", "390x844"])
        self.assertEqual(code, 0)
        self.assertIn("Updated screen type phone 390x844.", text)
        self.assertEqual(variants_db.get_variant(v["id"])["screen_type_id"], mobile_id)
        code, text = _run(["screen-type", "list"])
        self.assertIn("phone 390x844 (1 variant)", text)

        variants_db.remove_variant(v["id"])
        code, text = _run(["screen-type", "rm", "phone"])
        self.assertEqual(code, 0)
        self.assertIn("Removed screen type phone.", text)


class ScreenTypeUpgradeTests(unittest.TestCase):
    def test_existing_screen_variants_become_desktop_without_data_loss(self):
        # An old project DB must keep every variant (same id, file) and gain type desktop.
        d = Path(tempfile.mkdtemp(prefix="drift-st-")).resolve()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        db = d / "old.db"
        conn = sqlite3.connect(db)
        conn.executescript(FIXTURE.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO screens (name) VALUES ('Home')")
        conn.execute("INSERT INTO screen_variants (screen_id, file) VALUES (1, 'a.html')")
        conn.execute("INSERT INTO screen_variants (screen_id, file) VALUES (1, 'b.html')")
        conn.commit()
        conn.close()
        # bring it to v3 (the state before this goal), then to latest
        migrate.upgrade(db, [s for s in migrate.MIGRATIONS if s.version <= 3])
        conn = sqlite3.connect(db)
        before = conn.execute("SELECT id, file FROM variants ORDER BY id").fetchall()
        conn.close()
        self.assertEqual(len(before), 2)

        migrate.upgrade(db)
        conn = sqlite3.connect(db)
        self.addCleanup(conn.close)
        types = conn.execute("SELECT id, name, width, height FROM screen_types").fetchall()
        self.assertEqual([t[1:] for t in types], [("desktop", 1280, 800)])
        after = conn.execute(
            "SELECT id, file, screen_type_id FROM variants ORDER BY id").fetchall()
        self.assertEqual([(a[0], a[1]) for a in after], before)
        self.assertEqual({a[2] for a in after}, {types[0][0]})


class ScreenVariantTypeTests(DriftDBTestCase):
    def test_type_recorded_and_required_when_project_has_several(self):
        # Silent defaulting with 2+ types would put variants in the wrong viewport.
        from drift.db import screen_types
        screen = entities_db.create_entity("screen", "Home")
        only = screen_types.resolve(None)
        v1 = variants_db.create_variant("screen", screen["id"], "a.html", screen_type_id=only)
        self.assertEqual(v1["screen_type_id"], only)
        screen_types.add("mobile", 375, 667)
        with self.assertRaises(ValueError):
            screen_types.resolve(None)
        with self.assertRaises(ValueError):
            variants_db.create_variant("screen", screen["id"], "b.html")
        mobile = screen_types.resolve("mobile")
        v2 = variants_db.create_variant("screen", screen["id"], "b.html", screen_type_id=mobile)
        self.assertEqual(v2["screen_type_id"], mobile)


class ScreenshotSizeTests(DriftDBTestCase):
    def setUp(self):
        super().setUp()
        p = patch.object(cmd_top, "_running_server_info", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def test_screenshot_uses_type_size_unless_flags_given(self):
        # The type's viewport is the point of the feature; explicit flags still win.
        from drift.db import screen_types
        paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)
        (paths.DESIGN_DIR / "a.html").write_text("<html></html>", encoding="utf-8")
        t = screen_types.add("mobile", 375, 667)
        screen = entities_db.create_entity("screen", "Home")
        v = variants_db.create_variant("screen", screen["id"], "a.html", screen_type_id=t["id"])
        seen = []

        def fake(url, out, width, height, extra=None, timeout=30):
            seen.append((width, height))
            out.write_bytes(b"png")
            return subprocess.CompletedProcess([], returncode=0, stdout="", stderr="")

        def args(**kw):
            base = dict(type=None, id=None, variant_id=v["id"], width=None, height=None,
                        js=None, classes=[], element=None, route=None)
            base.update(kw)
            return argparse.Namespace(**base)

        with patch.object(cmd_top, "find_chrome", return_value="/x"), \
             patch.object(cmd_top, "run_chrome", fake):
            _cmd_screenshot(args())
            _cmd_screenshot(args(width=1000, height=500))
        self.assertEqual(seen, [(375, 667), (1000, 500)])


class ScreenTypeDocsTests(unittest.TestCase):
    def test_drift_md_documents_screen_types(self):
        # The skill file is what Claude reads; it must teach the commands.
        text = (REPO / "drift.md").read_text(encoding="utf-8")
        self.assertIn("## Screen types", text)
        for needle in ("screen-type add", "screen-type list", "screen-type edit",
                       "screen-type rm", "--screen-type", "set-variant-type"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()

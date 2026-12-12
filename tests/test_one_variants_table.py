"""Acceptance tests for t-047 (g-006): one variants table, plain variant ids."""

import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drift import paths
from drift.cli import cmd_top, main
from drift.db import deltas as deltas_db
from drift.db import entities as entities_db
from drift.db import get_db
from drift.db import migrate
from drift.db import positions as positions_db
from drift.db import variants as variants_db
from drift.server import api

from tests.serverutil import ServerCase
from tests.test_schema_upgrade import FIXTURE, _shape
from tests.testutil import DriftDBTestCase

DRIFT_MD = Path(__file__).resolve().parent.parent / "drift.md"


def _build_v2(db: Path) -> None:
    """A v2 DB (steps 1-2 only) with colliding variant ids across the three tables."""
    conn = sqlite3.connect(db)
    conn.executescript(FIXTURE.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    migrate.upgrade(db, steps=migrate.MIGRATIONS[:2])
    c = sqlite3.connect(db)
    c.execute("INSERT INTO screens (name) VALUES ('S1')")
    c.execute("INSERT INTO screens (name) VALUES ('S2')")
    c.execute("INSERT INTO components (name) VALUES ('C1')")
    c.execute("INSERT INTO flows (name) VALUES ('F1')")
    rows = [
        ("screen_variants", "screen_id", 1, 1, "s1a.html"),
        ("screen_variants", "screen_id", 2, 2, "s2a.html"),
        ("screen_variants", "screen_id", 7, 1, "s1gone.html"),
        ("component_variants", "component_id", 1, 1, "c1a.html"),
        ("component_variants", "component_id", 2, 1, "c1b.html"),
        ("flow_variants", "flow_id", 1, 1, "f1a.html"),
    ]
    for table, fk, vid, parent, f in rows:
        c.execute(f"INSERT INTO {table} (id, {fk}, file, label, screenshot, created_at) "
                  f"VALUES (?, ?, ?, ?, ?, '2026-01-01 00:00:00')", (vid, parent, f, "L-" + f, "shot-" + f))
    c.execute("DELETE FROM screen_variants WHERE id = 7")  # deleted top id still raises the floor
    c.execute("INSERT INTO board_positions VALUES ('screen', 1, 10.0, 20.0)")
    c.execute("INSERT INTO board_positions VALUES ('component', 1, 30.0, 40.0)")
    c.execute("INSERT INTO board_positions VALUES ('screen', 99, 1.0, 2.0)")  # dangling
    for et, eid, vid in [("screen", 1, 2), ("component", 1, 1), ("flow", 1, 1), ("screen", 1, 50), ("screen", 1, None)]:
        c.execute("INSERT INTO deltas (entity_type, entity_id, variant_id, type, target) "
                  "VALUES (?, ?, ?, 'layout', ?)", (et, eid, vid, f"{et}{vid}"))
    # usage rows: variant 1 belongs to screen 1 (kept), variant 2 belongs to screen 2 (row says screen 1: dropped)
    c.execute("INSERT INTO component_usage (component_id, screen_id, origin, variant_id, file) VALUES (1, 1, 'manual', 1, 'a')")
    c.execute("INSERT INTO component_usage (component_id, screen_id, origin, variant_id, file) VALUES (1, 1, 'manual', 2, 'b')")
    c.commit()
    c.close()


class OneVariantsTableTests(unittest.TestCase):
    def test_v2_upgrade_merges_three_tables_with_collisions(self):
        # Colliding ids across 3 tables must become distinct new ids above every old id
        # (incl. a deleted one), with every reference following its variant.
        d = Path(tempfile.mkdtemp(prefix="drift-v3-")).resolve()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        db = d / "old.db"
        _build_v2(db)
        migrate.upgrade(db)
        c = sqlite3.connect(db)
        vs = c.execute("SELECT id, file, label, screenshot, screen_id, component_id, flow_id FROM variants").fetchall()
        self.assertEqual(len(vs), 5)
        self.assertTrue(all(v[0] > 7 for v in vs))
        by_file = {v[1]: v for v in vs}
        self.assertEqual(by_file["c1b.html"][2:4], ("L-c1b.html", "shot-c1b.html"))
        self.assertEqual(by_file["s2a.html"][4:], (2, None, None))
        self.assertEqual(by_file["f1a.html"][4:], (None, None, 1))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM variants WHERE id <= 7").fetchone()[0], 0)
        pos = {r[0]: r[1:] for r in c.execute("SELECT variant_id, x, y FROM board_positions")}
        self.assertEqual(pos, {by_file["s1a.html"][0]: (10.0, 20.0), by_file["c1a.html"][0]: (30.0, 40.0)})
        dv = {r[0]: r[1] for r in c.execute("SELECT target, variant_id FROM deltas")}
        self.assertEqual(dv["screen2"], by_file["s2a.html"][0])
        self.assertEqual(dv["component1"], by_file["c1a.html"][0])
        self.assertEqual(dv["flow1"], by_file["f1a.html"][0])
        self.assertIsNone(dv["screen50"])
        self.assertIsNone(dv["screenNone"])
        cu = {r[0]: r[1] for r in c.execute("SELECT file, variant_id FROM component_usage")}
        self.assertEqual(cu, {"a": by_file["s1a.html"][0], "b": None})
        c.close()
        fresh = d / "fresh.db"
        fc = sqlite3.connect(fresh, isolation_level=None)
        migrate.create_fresh(fc)
        fc.close()
        self.assertEqual(_shape(db), _shape(fresh))


class VariantCleanupTests(DriftDBTestCase):
    def test_entity_and_variant_deletes_clean_positions_and_refs(self):
        # Deleting a parent removes variants and positions; deleting/moving a variant fixes refs.
        conn = get_db()
        count = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
        s1 = entities_db.create_entity("screen", "S1")
        s2 = entities_db.create_entity("screen", "S2")
        comp = entities_db.create_entity("component", "C")
        flow = entities_db.create_entity("flow", "F")
        v1 = variants_db.create_variant("screen", s1["id"], "a.html")["id"]
        v2 = variants_db.create_variant("screen", s1["id"], "b.html")["id"]
        vc = variants_db.create_variant("component", comp["id"], "c.html")["id"]
        vf = variants_db.create_variant("flow", flow["id"], "f.html")["id"]
        positions_db.save_positions("screen", s1["id"], [(v1, 1.0, 2.0), (v2, 3.0, 4.0)])
        positions_db.save_positions("component", comp["id"], [(vc, 5.0, 6.0)])
        deltas_db.add_delta("screen", s1["id"], "layout", variant_id=v1)
        conn.execute("INSERT INTO component_usage (component_id, screen_id, origin, variant_id, file) "
                     "VALUES (?, ?, 'manual', ?, 'x')", (comp["id"], s1["id"], v1))
        conn.commit()
        self.assertTrue(variants_db.delete_variant(v1))
        self.assertIsNone(conn.execute("SELECT variant_id FROM deltas").fetchone()[0])
        self.assertIsNone(conn.execute("SELECT variant_id FROM component_usage").fetchone()[0])
        self.assertEqual(count("SELECT COUNT(*) FROM board_positions WHERE variant_id = ?", v1), 0)
        self.assertIsNotNone(variants_db.move_variant(v2, s2["id"]))
        self.assertEqual(count("SELECT COUNT(*) FROM board_positions WHERE variant_id = ?", v2), 0)
        self.assertTrue(entities_db.delete_entity("component", comp["id"]))
        self.assertEqual(count("SELECT COUNT(*) FROM variants WHERE id = ?", vc), 0)
        self.assertEqual(count("SELECT COUNT(*) FROM board_positions WHERE variant_id = ?", vc), 0)
        self.assertTrue(entities_db.delete_entity("flow", flow["id"]))
        self.assertEqual(count("SELECT COUNT(*) FROM variants WHERE id = ?", vf), 0)
        self.assertTrue(entities_db.delete_entity("screen", s2["id"]))
        self.assertEqual(count("SELECT COUNT(*) FROM variants WHERE id = ?", v2), 0)


def _fake_chrome(record):
    def run(url, out, width, height, extra=None, timeout=30):
        record.append(url)
        out.write_bytes(b"png")
        return subprocess.CompletedProcess([], returncode=0, stdout="", stderr="")
    return run


class PlainIdTests(ServerCase):
    def setUp(self):
        super().setUp()
        cwd = os.getcwd()
        os.chdir(self.project_dir)
        self.addCleanup(os.chdir, cwd)
        paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)
        for f in ("a.html", "c.html"):
            (paths.DESIGN_DIR / f).write_text("<html><body>x</body></html>", encoding="utf-8")
        s = entities_db.create_entity("screen", "S")
        c = entities_db.create_entity("component", "C")
        self.sv = variants_db.create_variant("screen", s["id"], "a.html")["id"]
        self.cv = variants_db.create_variant("component", c["id"], "c.html")["id"]

    def _main(self, argv, server=None):
        out, err, urls = io.StringIO(), io.StringIO(), []
        with patch.object(cmd_top, "_running_server_info", return_value=server), \
             patch.object(cmd_top, "find_chrome", return_value="/usr/bin/fake-chrome"), \
             patch.object(cmd_top, "run_chrome", _fake_chrome(urls)), \
             contextlib.redirect_stderr(err):
            try:
                code = main(argv, out)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue() + err.getvalue(), urls

    def test_cli_and_compare_page_take_plain_ids_and_refuse_type_id(self):
        # A component variant id works with no --type; the old type:id form is refused naming the plain form.
        code, text, _ = self._main(["screenshot", "--variant-id", str(self.cv)])
        self.assertEqual(code, 0, text)
        shot = get_db().execute("SELECT screenshot FROM variants WHERE id = ?", (self.cv,)).fetchone()[0]
        self.assertTrue(shot)
        code, text, _ = self._main(["screenshot", "--variant-id", "screen:24"])
        self.assertNotEqual(code, 0)
        self.assertIn("plain", text)
        self.assertIn("24", text)
        code, text, urls = self._main(["compare", "--variant-ids", f"{self.sv},{self.cv}"], server={"port": 4242})
        self.assertEqual(code, 0, text)
        self.assertIn(f"ids={self.sv},{self.cv}", urls[0])
        _, text, urls = self._main(["compare", "--variant-ids", "screen:24,component:5"], server={"port": 4242})
        self.assertIn("plain", text)
        self.assertEqual(urls, [])
        status, _ = self.request("GET", f"/compare?ids={self.sv},{self.cv}")
        self.assertEqual(status, 200)
        status, body = self.request("GET", "/compare?ids=screen:24")
        self.assertEqual(status, 400)
        self.assertIn(b"plain", body)


class ApiVariantRouteTests(DriftDBTestCase):
    def test_select_patch_delete_work_for_all_three_types(self):
        # /api/variants/N is the one route family; no type segment, any variant type.
        def call(method, path, body=None):
            st, _, data = api.handle(method, path, {}, json.dumps(body).encode() if body else b"")
            return st, json.loads(data or b"null")
        for et in ("screen", "component", "flow"):
            ent = entities_db.create_entity(et, et.title())
            first = variants_db.create_variant(et, ent["id"], "a.html")["id"]
            other = variants_db.create_variant(et, ent["id"], "b.html")["id"]
            st, body = call("PUT", f"/api/variants/{other}/select")
            self.assertEqual(st, 200, (et, body))
            st, body = call("PATCH", f"/api/variants/{first}", {"label": "Renamed"})
            self.assertEqual(st, 200, (et, body))
            self.assertEqual(variants_db.get_variant(first)["label"], "Renamed")
            st, body = call("DELETE", f"/api/variants/{first}")
            self.assertEqual(st, 200, (et, body))
            self.assertIsNone(variants_db.get_variant(first))
        self.assertEqual(call("DELETE", "/api/variants/99999")[0], 404)


class DocsPlainIdTests(unittest.TestCase):
    def test_drift_md_documents_plain_variant_ids(self):
        # The skill file is the spec agents follow: no type:id form, screenshot --variant-id takes no --type.
        text = DRIFT_MD.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b(screen|component|flow):\d+", text))
        self.assertNotIn("type:id", text)
        self.assertNotIn("exists in 2+ types", text)
        lines = [l for l in text.splitlines() if l.strip().startswith("drift screenshot --variant-id")]
        self.assertTrue(lines)
        self.assertTrue(all("--type" not in l for l in lines), lines)
        self.assertIn("drift compare --variant-ids", text)

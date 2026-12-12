"""
tests/test_board_drag.py — acceptance tests for t-042 (board drag, push and tidy, g-016).

DB/API checks use scratch dirs; layout checks run real arrange.js in headless
Chrome (skipped without Chrome, d-046/d-049). Never touches ~/.drift.
"""

import html
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from drift.capture import chrome
from drift.db import entities, variants
from drift.server import api
from tests import test_board_core as _core
from tests.testutil import DriftDBTestCase


class PositionsSchema(unittest.TestCase):
    def test_v1_db_upgrades_with_positions_table_checks_and_cleanup(self):
        # An existing v1 DB must gain board_positions (with CHECKs), a backup, and
        # position rows must vanish with their variant or entity (no orphans).
        from drift.db import migrate
        d = Path(tempfile.mkdtemp(prefix="drift-pos-")).resolve()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        db = d / "design.db"
        sqlite3.connect(db).close()
        migrate.upgrade(db, migrate.MIGRATIONS[:1])
        res = migrate.upgrade(db)
        self.assertIsNotNone(res)
        self.assertEqual((res.old_version, res.new_version), (1, migrate.LATEST))
        self.assertTrue(res.backup.name.startswith("design.db.bak-v1"))
        self.assertTrue(res.backup.exists())
        fresh = d / "fresh.db"
        c = sqlite3.connect(fresh, isolation_level=None)
        migrate.create_fresh(c)
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], migrate.LATEST)
        self.assertEqual(c.execute("SELECT count(*) FROM board_positions").fetchone()[0], 0)
        c.close()

        c = sqlite3.connect(db)
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("INSERT INTO screens (name) VALUES ('S')")
        for f in ("a.html", "b.html"):
            c.execute("INSERT INTO variants (screen_id, file, screen_type_id) VALUES (1, ?, 1)", (f,))
        for bad in ((99, 0, 0), (1, float("inf"), 0), (1, 0, 1e10)):  # no such variant; x, y out of range
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("INSERT INTO board_positions VALUES (?, ?, ?)", bad)
        for vid in (1, 2):
            c.execute("INSERT INTO board_positions VALUES (?, 10, 20)", (vid,))
        c.execute("DELETE FROM variants WHERE id = 1")
        self.assertEqual(c.execute("SELECT variant_id FROM board_positions").fetchall(), [(2,)])
        c.execute("DELETE FROM screens WHERE id = 1")  # cascades to variant 2
        self.assertEqual(c.execute("SELECT count(*) FROM board_positions").fetchone()[0], 0)
        c.close()


class PositionsApi(DriftDBTestCase):
    def _put(self, path, payload):
        return api.handle("PUT", path, {}, json.dumps(payload).encode())

    def _poss(self, eid):
        ent = entities.get_entity("screen", eid)
        return {v["id"]: v["pos"] for v in ent["variants"]}

    def test_save_read_reject_and_clear_positions(self):
        # Saving replaces the entity's set atomically; a foreign variant or a
        # non-finite coordinate is a 400 that stores nothing; DELETE clears (Shift+T).
        s1 = entities.create_entity("screen", "One")
        s2 = entities.create_entity("screen", "Two")
        a = variants.create_variant("screen", s1["id"], "a.html")["id"]
        b = variants.create_variant("screen", s1["id"], "b.html")["id"]
        other = variants.create_variant("screen", s2["id"], "c.html")["id"]
        path = f"/api/screens/{s1['id']}/positions"

        status, _, body = self._put(path, {"positions": [
            {"variant_id": a, "x": 10.5, "y": -20}, {"variant_id": b, "x": 1600, "y": 0}]})
        self.assertEqual(status, 200, body)
        self.assertEqual(self._poss(s1["id"]), {a: {"x": 10.5, "y": -20}, b: {"x": 1600, "y": 0}})

        before = self._poss(s1["id"])
        bad_payloads = [
            {"positions": [{"variant_id": a, "x": 1, "y": 1}, {"variant_id": other, "x": 2, "y": 2}]},
            {"positions": [{"variant_id": a, "x": 5, "y": 5}, {"variant_id": b, "x": "nan", "y": 0}]},
        ]
        for p in bad_payloads:
            self.assertEqual(self._put(path, p)[0], 400)
        raw = b'{"positions":[{"variant_id": %d, "x": 1e999, "y": 0}]}' % a
        self.assertEqual(api.handle("PUT", path, {}, raw)[0], 400)
        self.assertEqual(self._poss(s1["id"]), before)
        self.assertIsNone(self._poss(s2["id"])[other])

        status, _, _ = api.handle("DELETE", path, {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(self._poss(s1["id"]), {a: None, b: None})


class ArrangeHarness(_core.ZoomHarness):
    def _run(self):  # same server, arrange_harness page
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/arrange_harness.html"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    # unittest would re-run the inherited zoom test here; shadow it away
    test_zoom_sse_and_keys_modules_in_chrome = None

    def test_push_moves_frames_out_of_the_way_and_lane_follows(self):
        # Dragging A over B must shove B (and C behind it) along +x with the gap,
        # never overlap, grow the lane while dragging, fit on drop, and scale
        # pointer deltas by 1/zoom (100px at 0.5 = 200 world px).
        r = self._run()
        self.assertEqual(r["worldDelta"], {"dx": 200, "dy": -80})
        p = r["push"]["rects"]
        self.assertEqual(p[0]["x0"], 1000)
        self.assertEqual(p[1]["x0"], 1000 + 1440 + 110)
        self.assertEqual(p[2]["x0"], p[1]["x1"] + 110)
        self.assertFalse(r["push"]["overlap"])
        self.assertEqual(r["moves"], [False] * 5)
        lane = r["lane"]
        self.assertGreaterEqual(lane["laneDrag"]["x1"], p[2]["x1"])
        self.assertGreaterEqual(lane["laneDragBack"]["x1"], lane["laneDrag"]["x1"])  # grow-only
        self.assertLess(lane["laneDrop"]["x1"], lane["laneDrag"]["x1"])  # fits on drop
        bb_x1 = max(x["x1"] for x in lane["backRects"])
        self.assertLessEqual(lane["laneDrop"]["x1"] - bb_x1, 200)  # hugs the frames

    def test_tidy_one_row_by_x_or_creation_order(self):
        # Tidy lines frames up at y=0 with a fixed gap; "x" orders by current
        # position, creation order keeps list order.
        r = self._run()
        self.assertEqual(r["orderByX"], [1, 2, 0])
        for key, order in (("tidyX", [1, 2, 0]), ("tidyCreated", [0, 1, 2])):
            out, src = r[key], r["input"]
            self.assertEqual(len(out), 3)
            x = 0
            for i in order:
                self.assertEqual(out[i]["x0"], x, key)
                self.assertEqual(out[i]["y0"], 0, key)
                self.assertEqual(out[i]["x1"] - out[i]["x0"], 1440)
                self.assertEqual(out[i]["y1"] - out[i]["y0"], src[i]["y1"] - src[i]["y0"])
                x = out[i]["x1"] + 110


class BoardRenderHarness(_core.ZoomHarness):
    test_zoom_sse_and_keys_modules_in_chrome = None

    def test_board_places_saved_unsaved_and_resolves_height_change(self):
        # Saved positions render where saved; an unsaved variant goes after the
        # rightmost frame; a frame growing after load pushes its neighbour apart
        # locally, without saving anything.
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/board_drag_harness.html"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        r = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", r, r.get("error"))
        a, b, c, d = r["before"]
        self.assertEqual((a["x0"], a["y0"]), (0, 0))
        self.assertEqual((b["x0"], b["y0"]), (0, 1100))
        self.assertEqual((c["x0"], c["y0"]), (3000, 50))
        self.assertGreaterEqual(d["x0"], c["x1"])
        self.assertFalse(r["overlapAfter"], r["after"])
        self.assertEqual(r["writes"], [])


if __name__ == "__main__":
    unittest.main()

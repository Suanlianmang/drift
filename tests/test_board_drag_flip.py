"""
tests/test_board_drag_flip.py — regression for t-045 (dragging far swaps frames instead of pushing).

Real arrange.js in headless Chrome (skipped without Chrome, d-046). Push is re-run
from the drag-start base on every move (d-061).
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests import test_board_core as _core

GAP = 110


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class PushKeepsAhead(_core.ZoomHarness):
    test_zoom_sse_and_keys_modules_in_chrome = None  # inherited; not ours

    def _run(self):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/arrange_flip_harness.html"
        res = chrome.dump_dom(url, timeout=20)
        self.assertNotEqual(res.returncode, 124, "Chrome timed out")
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_dragging_past_centre_pushes_ahead_not_swaps(self):
        d = self._run()
        for dx in ("1600", "2500"):
            r = d["res"][dx]
            self.assertGreaterEqual(r["b"]["x0"], r["a"]["x1"] + GAP, f"x drag {dx}: B not ahead of A")
            self.assertFalse(r["overlap"])
        v = d["vert"]
        self.assertGreaterEqual(v["b"]["y0"], v["a"]["y1"] + GAP, "y drag: B not ahead of A")
        self.assertFalse(v["overlap"])

    def test_retreat_replaces_from_base_never_past_it(self):
        d = self._run()
        # far drag keeps B ahead; retreating re-places B from base: follows only while overlapped
        self.assertGreaterEqual(d["res"]["2500"]["b"]["x0"], d["res"]["2500"]["a"]["x1"] + GAP)
        self.assertEqual(d["res"]["1000"]["b"]["x0"], 2550)
        self.assertEqual(d["res"]["200"]["b"]["x0"], 1750)
        self.assertEqual(d["res"]["-500"]["b"]["x0"], 1550)
        for r in d["res"].values():
            self.assertGreaterEqual(r["b"]["x0"], 1550)
            self.assertFalse(r["overlap"])

    def test_swept_past_frame_stays_ahead_and_sweep_keeps_sides(self):
        d = self._run()
        for dx in ("3100", "5000"):
            r = d["res"][dx]
            self.assertGreaterEqual(r["b"]["x0"], r["a"]["x1"] + GAP, f"swept past {dx}: B not ahead of A")
            self.assertFalse(r["overlap"])
        for dx, r in d["mirror"].items():  # frame 1 dragged left past frame 0
            self.assertGreaterEqual(r["b"]["x0"], r["a"]["x1"] + GAP, f"mirror {dx}: frame 0 not ahead")
            self.assertFalse(r["overlap"])
        v = d["vsweep"]
        self.assertGreaterEqual(v["b"]["y0"], v["a"]["y1"] + GAP, "y swept past: B not ahead of A")
        self.assertFalse(v["overlap"])
        self.assertEqual(d["sideChanges"], 0)
        self.assertFalse(d["sweepOverlap"])

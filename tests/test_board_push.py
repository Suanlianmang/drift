"""
tests/test_board_push.py — acceptance tests for t-048 (board drag and push, g-016).

Real board in headless Chrome (skipped without Chrome, d-046): synthetic pointer
events in small screen-px steps go through canvas.js -> board.js -> arrange.js,
and every frame's rect is read back after each move. Rects are [x0, y0, x1, y1]
in lane world px; frames are 1440 x 900 (tests/js/design/tall.html).
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests import test_board_core as _core

GAP = 110
EPS = 0.5  # style.left/top round world px in the DOM


def _overlap(p, q):
    return p[0] < q[2] - EPS and q[0] < p[2] - EPS and p[1] < q[3] - EPS and q[1] < p[3] - EPS


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class BoardPush(_core.ZoomHarness):
    test_zoom_sse_and_keys_modules_in_chrome = None  # inherited; not ours

    def _page(self, page):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/{page}"
        res = chrome.dump_dom(url, timeout=30)
        self.assertNotEqual(res.returncode, 124, f"{page}: Chrome timed out (push hang?)")
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def _drag(self, scenario, dragged):
        d = self._page(f"board_push_harness.html?s={scenario}")
        self.assertGreater(len(d["trace"]), 0)
        self.assertEqual(d["writes"], ["PUT /api/screens/1/positions"], "saved once, on pointer-up")
        for k, rects in enumerate(d["trace"]):
            for i in range(len(rects)):
                for j in range(i + 1, len(rects)):
                    self.assertFalse(_overlap(rects[i], rects[j]), f"{scenario} move {k}: frames {i},{j} overlap")
            # no freeze: the dragged frame is always under the pointer
            want = d["want"][k]
            got = [rects[dragged][0] - d["start"][dragged][0], rects[dragged][1] - d["start"][dragged][1]]
            self.assertLess(max(abs(got[0] - want[0]), abs(got[1] - want[1])), 1, f"{scenario} move {k}: dragged frame lags the pointer")
        return d["start"], d["trace"], d["end"]

    def _untouched(self, scenario, start, trace, frames):
        for k, rects in enumerate(trace):
            for j in frames:
                self.assertEqual(rects[j], start[j], f"{scenario} move {k}: untouched frame {j} moved")

    def _one_axis(self, scenario, start, trace, frames, axis):
        # A pushed frame moves along `axis` only, and only forward (+), never past its start.
        a, c = (0, 1) if axis == "x" else (1, 0)
        for k, rects in enumerate(trace):
            for j in frames:
                self.assertEqual(rects[j][c], start[j][c], f"{scenario} move {k}: frame {j} left its {axis} line")
                self.assertGreaterEqual(rects[j][a], start[j][a] - EPS, f"{scenario} move {k}: frame {j} pulled past start")

    def test_sideways_drag_through_a_row_pushes_only_the_frames_ahead(self):
        # B is dragged right through a row of 6 with a slight drift down, then back.
        # A (behind) and the second row (never reached) stay put; C..F are pushed
        # right in a chain, stay ahead of B with the gap, and end where they began.
        start, trace, end = self._drag("row", 1)
        self._untouched("row", start, trace, [0, 6, 7, 8])
        self._one_axis("row", start, trace, [2, 3, 4, 5], "x")
        for k, rects in enumerate(trace):
            for p, q in zip(range(1, 5), range(2, 6)):
                if rects[q] != start[q]:
                    self.assertGreaterEqual(rects[q][0], rects[p][2] + GAP - EPS, f"row move {k}: frame {q} not ahead of {p}")
        far = max(trace, key=lambda r: r[1][0])
        self.assertGreater(far[5][0], start[5][0] + 5000, "chain did not reach the row's end")
        self.assertEqual(end, start)

    def test_corner_contact_pushes_along_the_drag_only(self):
        # A dragged right with a drift down catches H (row 2) at its corner: H
        # moves right only, never down; B (row 1, never reached) stays put.
        start, trace, _ = self._drag("corner", 0)
        self._untouched("corner", start, trace, [2])
        self._one_axis("corner", start, trace, [1], "x")
        self.assertGreater(trace[-1][1][0], start[1][0], "corner contact did not push H")
        # H (row 2) dragged right with a drift up catches B (row 1): B never jumps up.
        start, trace, _ = self._drag("cornerup", 2)
        self._untouched("cornerup", start, trace, [0])
        self._one_axis("cornerup", start, trace, [1], "x")
        self.assertGreater(trace[-1][1][0], start[1][0], "corner contact did not push B")

    def test_corner_from_below_moves_frames_sideways_only(self):
        # H (row 2) dragged right with a drift up undercuts D (mostly behind H) and
        # E (ahead): row 1 moves along x only, D's side away from H, E's ahead;
        # nothing jumps up, the drag never stalls, and all return on the way back.
        start, trace, end = self._drag("undercut", 7)
        self._untouched("undercut", start, trace, [6])
        for k, rects in enumerate(trace):
            for j in range(6):
                self.assertEqual(rects[j][1], start[j][1], f"undercut move {k}: frame {j} jumped vertically")
        peak = trace[len(trace) // 2 - 1]
        self.assertLess(peak[3][2], peak[7][0], "D not kept on its side (left of H)")
        self.assertGreater(peak[4][0], peak[7][2], "E not kept ahead of H")
        self.assertEqual(end, start)

    def test_turning_drag_keeps_each_frames_push_axis(self):
        # A pushes B right, then turns down into C: B never moves vertically (it
        # was met sideways), C is pushed straight down.
        start, trace, _ = self._drag("turn", 0)
        self._one_axis("turn", start, trace, [1], "x")
        self._one_axis("turn", start, trace, [2], "y")
        self.assertGreater(max(r[1][0] for r in trace), start[1][0], "B was never pushed")
        self.assertGreater(trace[-1][2][1], start[2][1], "C was never pushed")

    def test_vertical_drag_pushes_the_column_down_only(self):
        start, trace, end = self._drag("vert", 0)
        self._untouched("vert", start, trace, [3])
        self._one_axis("vert", start, trace, [1, 2], "y")
        self.assertEqual(end, start)

    def test_fast_far_drag_never_flips_and_returns_home(self):
        # Huge pointer jumps: pushed frames stay ahead (no flip to the other
        # side of the dragged frame) and come back to their start, not past it.
        start, trace, end = self._drag("far", 0)
        self._one_axis("far", start, trace, [1, 2], "x")
        for k, r in enumerate(trace):
            if r[1] != start[1]:
                self.assertGreaterEqual(r[1][0], r[0][2] + GAP - EPS, f"far move {k}: B flipped behind A")
            if r[2] != start[2]:
                self.assertGreaterEqual(r[2][0], r[1][2] + GAP - EPS, f"far move {k}: C flipped behind B")
        self.assertGreater(trace[0][2][0], start[2][0], "far jump did not push the chain")
        self.assertEqual(end, start)

    def test_push_always_terminates_without_overlap(self):
        # Fuzzed drag sequences (small and huge steps, fractional zoom) on the pure
        # API: every call returns, no overlap ever, a pushed frame is off its start
        # on one axis only, inputs are never mutated; t-044's 3px/7px at zoom 0.3.
        d = self._page("arrange_drag_harness.html")
        self.assertEqual(d["runs"], 600)
        self.assertIsNone(d["lagAt"], "a drag step stalled (push bound hit)")
        self.assertIsNone(d["overlapAt"])
        self.assertIsNone(d["twoAxes"])
        self.assertFalse(d["t044Overlap"])
        self.assertFalse(d["mutated"])
        # a dropped frame closer than the gap is not shoved by the next relayout
        self.assertTrue(d["resolveKeepsNear"])
        self.assertTrue(d["resolveParts"])


if __name__ == "__main__":
    unittest.main()

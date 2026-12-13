"""
tests/test_board_push.py — the board's drag and push rules.

Real board in headless Chromium via Playwright: synthetic pointer
events in small screen-px steps go through canvas.js -> board.js -> arrange.js,
and every frame's rect is read back after each move. Rects are [x0, y0, x1, y1]
in lane world px; frames are 1440 x 900 (tests/js/design/grow.html).
"""

import http.server
import json
import threading
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

UI = Path(__file__).resolve().parent.parent / "drift" / "ui"
HARNESS_DIR = Path(__file__).resolve().parent / "js"

GAP = 110
EPS = 0.5  # style.left/top round world px in the DOM
# Continuity: in one small pointer move, no other frame may move more than the
# dragged frame did plus SLACK world px. arrange.js: a push moves a frame by
# what its pusher moved (+ GROW 8 when its clearance widens back toward the
# gap); a released frame slides home at most (step + RET 40) per sub-step.
SLACK = 50


def _overlap(p, q):
    return p[0] < q[2] - EPS and q[0] < p[2] - EPS and p[1] < q[3] - EPS and q[1] < p[3] - EPS


def _across(p, q, a):
    c = 1 - a
    return p[c] < q[c + 2] - EPS and q[c] < p[c + 2] - EPS


class BoardPush(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui, harness = UI, HARNESS_DIR

        class H(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                path = path.split("?")[0]
                if path.startswith("/ui/"):
                    return str(ui / path[len("/ui/"):])
                return str(harness / path.lstrip("/"))

            def log_message(self, *a):
                pass

        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.srv.shutdown()
        cls.srv.server_close()

    def _page(self, page):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/{page}"
        context = self.browser.new_context(viewport={"width": 1280, "height": 800})
        try:
            tab = context.new_page()
            tab.goto(url)
            # the harness replaces #result's "pending" when done; a push hang times out here
            tab.wait_for_function("document.getElementById('result').textContent !== 'pending'", timeout=30000)
            data = json.loads(tab.text_content("#result"))
        finally:
            context.close()
        self.assertNotIn("error", data, data.get("error"))
        return data

    def _drag(self, scenario, dragged, continuous=True, saves=1):
        # Every move: no overlap, the dragged frame under the pointer, every
        # other frame on its own side of the dragged frame along the axis it
        # was pushed on, and (small steps) no frame jumps; saved once.
        d = self._page(f"board_push_harness.html?s={scenario}")
        self.assertEqual(d["errors"], [], f"{scenario}: page errors")
        self.assertGreater(len(d["trace"]), 0)
        self.assertEqual(d["writes"], ["PUT /api/screens/1/positions"] * saves, "saved once per drop")
        start, prev = d["start"], d["start"]
        for k, rects in enumerate(d["trace"]):
            live = [j for j, r in enumerate(rects) if r is not None]
            for i in live:
                for j in live:
                    if i < j:
                        self.assertFalse(_overlap(rects[i], rects[j]), f"{scenario} move {k}: frames {i},{j} overlap")
            want = d["want"][k]
            got = [rects[dragged][0] - start[dragged][0], rects[dragged][1] - start[dragged][1]]
            self.assertLess(max(abs(got[0] - want[0]), abs(got[1] - want[1])), 1, f"{scenario} move {k}: dragged frame lags the pointer")
            self._own_side(scenario, k, start, rects, dragged)
            if continuous and k not in d["events"]:
                step = abs(rects[dragged][0] - prev[dragged][0]) + abs(rects[dragged][1] - prev[dragged][1])
                for j in live:
                    if j == dragged or prev[j] is None:
                        continue
                    jump = abs(rects[j][0] - prev[j][0]) + abs(rects[j][1] - prev[j][1])
                    self.assertLessEqual(jump, step + SLACK, f"{scenario} move {k}: frame {j} jumped {jump:.0f} px (drag moved {step:.0f})")
            prev = rects
        self.up = d["up"]  # rects right after pointer-up
        self.saved = d["saved"]  # [x, y] per frame, per PUT
        return start, d["trace"], d["end"]

    def _own_side(self, scenario, k, start, rects, m):
        # A pushed frame in the dragged frame's lane stays on the side it was pushed to.
        for j, r in enumerate(rects):
            if j == m or r is None or start[j] is None:
                continue
            for a in (0, 1):
                d = r[a] - start[j][a]
                if abs(d) <= EPS or not _across(r, rects[m], a):
                    continue
                if d > 0:
                    self.assertGreaterEqual(r[a], rects[m][a + 2] - EPS, f"{scenario} move {k}: frame {j} behind the dragged frame")
                else:
                    self.assertLessEqual(r[a + 2], rects[m][a] + EPS, f"{scenario} move {k}: frame {j} behind the dragged frame")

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

    def test_corner_contact_pushes_smoothly_along_one_axis(self):
        # A dragged right with a drift down: its bottom edge enters H (row 2)
        # while A already spans H sideways. H is pushed down by what A comes
        # down (smallest move), never flung sideways; B (row 1) stays put.
        start, trace, _ = self._drag("corner", 0)
        self._untouched("corner", start, trace, [2])
        self._one_axis("corner", start, trace, [1], "y")
        self.assertGreater(trace[-1][1][1], start[1][1], "corner contact did not push H")
        self.assertGreaterEqual(trace[-1][1][1], trace[-1][0][3], "H not below A")
        # H (row 2) dragged right with a drift up into B (row 1): B goes up with H, smoothly.
        start, trace, _ = self._drag("cornerup", 2)
        self._untouched("cornerup", start, trace, [0])
        for k, rects in enumerate(trace):
            self.assertEqual(rects[1][0], start[1][0], f"cornerup move {k}: B left its y line")
        self.assertLess(trace[-1][1][1], start[1][1], "corner contact did not push B")

    def test_corner_from_below_moves_each_frame_on_one_axis(self):
        # H (row 2) dragged right with a drift up reaches up into D and E: each
        # moves on one axis only, smoothly, stays clear of H; nothing else in
        # row 1 moves, the drag never stalls, and all return on the way back.
        start, trace, end = self._drag("undercut", 7)
        self._untouched("undercut", start, trace, [0, 1, 2, 6])
        for k, rects in enumerate(trace):
            for j in (3, 4, 5):
                self.assertTrue(rects[j][0] == start[j][0] or rects[j][1] == start[j][1], f"undercut move {k}: frame {j} off on two axes")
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
        # Huge pointer jumps (900 screen px; big moves allowed, so no continuity
        # bound): pushed frames stay ahead and come back to their start, not past it.
        start, trace, end = self._drag("far", 0, continuous=False)
        self._one_axis("far", start, trace, [1, 2], "x")
        for k, r in enumerate(trace):
            if r[1] != start[1]:
                self.assertGreaterEqual(r[1][0], r[0][2] + GAP - EPS, f"far move {k}: B flipped behind A")
            if r[2] != start[2]:
                self.assertGreaterEqual(r[2][0], r[1][2] + GAP - EPS, f"far move {k}: C flipped behind B")
        self.assertGreater(trace[0][2][0], start[2][0], "far jump did not push the chain")
        self.assertEqual(end, start)

    def test_diagonal_drag_out_of_a_cluster_is_smooth(self):
        # 45 degrees out of a 2x2 cluster (heading ties x/y): every frame moves on
        # one axis, smoothly, and none lands on the far side of A (checked by _drag).
        start, trace, _ = self._drag("diag45", 0)
        self._untouched("diag45", start, trace, [4, 5])
        for k, rects in enumerate(trace):
            for j in (1, 2, 3):
                self.assertTrue(rects[j][0] == start[j][0] or rects[j][1] == start[j][1], f"diag45 move {k}: frame {j} off on two axes")
        self.assertGreater(trace[-1][3][1] - start[3][1] + trace[-1][3][0] - start[3][0], 0, "D was never pushed")

    def test_frame_closer_than_gap_is_not_shoved(self):
        # B sits 60 px right of A (a drop can leave it so). A slides down past it
        # and back: B is never overlapped, so it never moves.
        start, trace, end = self._drag("near", 0)
        self._untouched("near", start, trace, [1, 2])
        self.assertEqual(end, start)

    def test_released_frame_glides_home_and_saves_after(self):
        # A pushes B right, then slides down off it: B goes home a bounded step
        # at a time (checked by _drag), keeps going after the drop, and the drop
        # saves once B is home.
        start, trace, end = self._drag("release", 0)
        self.assertGreater(max(r[1][0] for r in trace), start[1][0] + 500, "B was never pushed")
        self.assertGreater(self.up[1][0], start[1][0], "B was home before the drop (nothing to glide)")
        self.assertEqual(end[1], start[1], "B did not get home after the drop")

    def test_out_and_back_at_45_degrees_never_jumps(self):
        # Verifier round 2: A out at 45 deg under B's corner and straight back. B,
        # pushed right and gliding home, is met again from below: it is pushed up
        # by what A moves (per-move bound in _drag), never flung past A.
        start, trace, end = self._drag("outback45", 0)
        self.assertGreater(max(r[1][0] for r in trace), start[1][0], "B was never pushed")
        self.assertEqual(end, start)

    def test_regrab_while_frames_glide_home_saves_them_home(self):
        # Dropped while B glides home, grabbed again at once and nudged: B is
        # brought home at the re-grab (saved), and the second drop saves it home too.
        start, trace, end = self._drag("regrab", 0, saves=2)
        self.assertGreater(self.up[1][0], start[1][0], "B was home before the drop (nothing to glide)")
        self.assertEqual(end[1], start[1], "B stranded off home")
        self.assertEqual(self.saved[0][1], start[1][:2])
        for j, r in enumerate(end):
            for a in (0, 1):
                self.assertAlmostEqual(self.saved[-1][j][a], r[a], delta=EPS, msg="saved layout is not the settled one")

    def test_leaving_the_view_mid_glide_still_saves_once(self):
        start, trace, _ = self._drag("leave", 0)
        self.assertGreater(self.up[1][0], start[1][0], "B was home before the drop (nothing to glide)")
        self.assertEqual(self.saved[0][1], start[1][:2], "B not saved home")

    def test_drop_with_a_glide_step_pending_raises_nothing(self):
        # The last move snaps home in one jump with a glide step still queued;
        # the drop settles and saves, and the queued step must not throw (_drag
        # checks uncaught errors, incl. from animation-frame callbacks).
        start, trace, end = self._drag("snapback", 0, continuous=False)
        self.assertEqual(end, start)

    def test_variant_added_mid_drag_is_laid_out_and_the_drag_goes_on(self):
        start, trace, _ = self._drag("sseAdd", 0)
        self.assertIsNone(trace[0][3])
        self.assertIsNotNone(trace[-1][3], "added variant not laid out")

    def test_variant_removed_mid_drag_keeps_dragging_the_same_frame(self):
        # A (before the dragged B) is removed: B stays under the pointer (checked by _drag).
        start, trace, _ = self._drag("sseRemove", 1)
        self.assertIsNone(trace[-1][0])

    def test_frame_grown_mid_drag_keeps_its_new_height(self):
        start, trace, _ = self._drag("sseGrow", 0)
        self.assertEqual(start[1][3] - start[1][1], 900)
        for k, rects in enumerate(trace[-20:]):
            self.assertEqual(rects[1][3] - rects[1][1], 1300, f"sseGrow late move {k}: B lost its new height")

    def test_diagonal_angle_sweep_is_continuous_and_never_flips(self):
        # Pure API, 2x2 cluster (+ left, + above), A dragged out at 15..75 degrees
        # both ways in 6 screen px moves at zoom 0.19 (incl. the 45-degree tie).
        d = self._page("arrange_drag_harness.html")
        self.assertEqual(len(d["sweep"]), 14)
        for deg, r in d["sweep"].items():
            self.assertIsNone(r["bad"], f"{deg} deg: {r['bad']}")
            self.assertLessEqual(r["worst"], SLACK, f"{deg} deg: a frame jumped {r['worst']} px more than the drag")

    def test_frames_closer_than_gap_move_only_when_pushed(self):
        d = self._page("arrange_drag_harness.html")
        self.assertTrue(d["nearOk"]["zero"], "a zero drag moved a frame")
        self.assertTrue(d["nearOk"]["slide"], "sliding past a near frame moved it")
        self.assertTrue(d["nearOk"]["one"], "a 1 px push did not move the near frame 1 px")

    def test_wiggly_drags_never_need_the_fallback_and_never_jump(self):
        # Straight, out-and-back, circling, back-and-forth and random-walk paths
        # in 6 screen px moves at zooms 0.1..1 over 4 layouts (pure API).
        d = self._page("arrange_drag_harness.html")
        self.assertEqual(set(d["paths"]), {"straight", "outback", "circle", "backforth", "walk"})
        for kind, r in d["paths"].items():
            self.assertGreater(r["drags"], 0)
            self.assertEqual(r["forced"], 0, f"{kind}: {r['forced']} of {r['drags']} drags needed settle()")
            self.assertEqual(r["overlap"], 0, f"{kind}: overlap")
            self.assertLessEqual(r["worst"], SLACK, f"{kind}: a frame jumped {r['worst']} px more than the drag")

    def test_push_always_terminates_without_overlap(self):
        # Fuzzed drag sequences (small and huge steps, fractional zoom) on the pure
        # API: every call returns, no overlap ever, a pushed frame is off its start
        # on one axis only, inputs are never mutated; t-044's 3px/7px at zoom 0.3.
        d = self._page("arrange_drag_harness.html")
        self.assertEqual(d["runs"], 600)
        self.assertIsNone(d["lagAt"], "a drag step stalled (push bound hit)")
        self.assertIsNone(d["jumpAt"], "a small pointer step made a frame jump")
        # settle() is a safety net for huge pointer jumps only
        self.assertEqual(d["forcedMoves"], 0, f"settle() ran in {d['forcedMoves']} of {d['smallMoves']} small moves")
        self.assertIsNone(d["overlapAt"])
        self.assertFalse(d["t044Overlap"])
        self.assertFalse(d["mutated"])
        # a dropped frame closer than the gap is not shoved by the next relayout
        self.assertTrue(d["resolveKeepsNear"])
        self.assertTrue(d["resolveParts"])


if __name__ == "__main__":
    unittest.main()

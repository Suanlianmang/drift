"""
tests/test_elements_board.py — acceptance tests for t-041 (Elements board, g-018).

Python tests cover review_state and the API; Chrome tests (d-046, skipped without
Chrome) drive the board through tests/js/elements_harness.html. Never touches ~/.drift.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from drift.db import elements as elements_db
from drift.db import prefs
from drift.server import api
from tests import test_board_core
from tests.testutil import DriftDBTestCase


def _row(current, preferred, drifted=False):
    return {"param": "p", "current": current, "preferred": preferred, "scope": "element", "drifted": drifted}


class ReviewState(unittest.TestCase):
    def test_review_state_table(self):
        # One status per element, computed once in Python (d-054 option A): rows with
        # no current value are ignored, drifted beats unpreferred beats approved.
        rs = prefs.review_state
        self.assertEqual(rs([]), "proposed")
        self.assertEqual(rs([_row(None, "x")]), "proposed")
        self.assertEqual(rs([_row("a", "a"), _row("b", "b")]), "approved")
        self.assertEqual(rs([_row("a", "a"), _row("b", "c", True)]), "drifted")
        self.assertEqual(rs([_row("a", "a"), _row("b", None)]), "proposed")
        self.assertEqual(rs([_row("b", None), _row("b", "c", True)]), "drifted")


class ApiCarriesDiffAndState(DriftDBTestCase):
    def test_list_and_detail_carry_diff_and_state(self):
        # The detail view's preferred-value column needs `diff`; tiles need `state`.
        el = elements_db.create_element("button", "primary")
        elements_db.set_param(el["id"], "bg", "#111111", source="set")
        api.handle("POST", f"/api/elements/{el['id']}/approve", {}, b'{"scope": "element"}')
        elements_db.set_param(el["id"], "bg", "#222222", source="set")
        for path in ("/api/elements", f"/api/elements/{el['id']}"):
            res = api.handle("GET", path, {}, b"")
            data = json.loads(res.body if hasattr(res, "body") else res[2])
            item = data[0] if isinstance(data, list) else data
            self.assertEqual(item["state"], "drifted", path)
            row = item["diff"][0]
            self.assertEqual((row["param"], row["current"], row["preferred"], row["drifted"]),
                             ("bg", "#222222", "#111111", True), path)


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class ElementsBoardInChrome(unittest.TestCase):
    setUp = test_board_core.ZoomHarness.setUp
    _stop = test_board_core.ZoomHarness._stop

    def _run(self, mode):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/elements_harness.html?mode={mode}"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_list_groups_tiles_by_kind_with_state_and_click_opens_board(self):
        # Colour/type/motion/other columns in KINDS order (no Space: no such element),
        # each tile tagged kind+state; clicking a tile opens its element board.
        r = self._run("list")
        self.assertEqual(r["heads"], ["Colour", "Type", "Motion", "Other"], r)
        got = {next(k for k in ("color/primary", "type/heading", "motion/default", "button/primary") if k in t["text"]):
               (t["kind"], t["state"]) for t in r["tiles"]}
        self.assertEqual(got, {
            "color/primary": ("colour", "approved"), "type/heading": ("type", "drifted"),
            "motion/default": ("motion", "proposed"), "button/primary": ("other", "drifted")}, r)
        self.assertEqual(r["hash"], "#/element?key=type/heading", r)

    def test_param_edit_is_live_in_every_frame_then_patches_and_approves(self):
        # Typing updates --bg in both usage iframes and the swatch before any request;
        # change saves via PATCH, Approve posts scope=element (acceptance 3).
        r = self._run("detail")
        self.assertEqual(sorted(r["frames"]), ["el_a.html", "el_b.html"], r)
        self.assertEqual(r["live"], ["#abcdef", "#abcdef"], r)
        self.assertEqual(r["sampleVar"], ["#abcdef"], r)
        self.assertEqual([(c["method"], c["url"], c["body"]) for c in r["calls"]], [
            ("PATCH", "/api/elements/4/params", {"bg": "#abcdef"}),
            ("POST", "/api/elements/4/approve", {"scope": "element"})], r)

    def test_element_without_usage_shows_calm_note_and_full_inspector(self):
        # No usage: board-empty note, no frames, inspector still lists every param
        # (current params plus diff params) so the element stays editable (acceptance 4).
        r = self._run("empty")
        self.assertEqual(r["frames"], [], r)
        self.assertGreaterEqual(r["empty"], 1, r)
        self.assertEqual(r["rows"], ["bg", "label", "padding"], r)
        self.assertGreaterEqual(r["sample"], 1, r)


if __name__ == "__main__":
    unittest.main()

"""
tests/test_board_drag_hang.py — regression for t-044 (board freezes while dragging, g-016).

Runs the real arrange.js in headless Chrome (skipped without Chrome, d-046).
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests import test_board_core as _core


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class PushTerminates(_core.ZoomHarness):
    test_zoom_sse_and_keys_modules_in_chrome = None  # inherited; not ours

    def test_push_at_fractional_zoom_terminates_without_overlap(self):
        # Dragging frame 0 by 3px/7px at zoom 0.3 gives fractional world deltas;
        # push() must return (no float-rounding infinite loop in clear()) and
        # leave no overlap, also across a sweep of zooms/deltas.
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/arrange_hang_harness.html"
        res = chrome.dump_dom(url, timeout=20)
        self.assertNotEqual(res.returncode, 124, "push hung: Chrome timed out")
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        self.assertFalse(data["freeze"])
        self.assertFalse(data["sweepOverlap"])

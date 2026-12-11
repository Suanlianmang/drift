"""
tests/test_board_select.py — regression test for t-035 (dblclick selects frame content, g-009).

Headless-Chrome harness (skipped without Chrome). Never touches ~/.drift.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests.test_board_core import ZoomHarness


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class BoardNoNativeSelection(unittest.TestCase):
    setUp = ZoomHarness.setUp
    _stop = ZoomHarness._stop

    def test_world_blocks_selection_but_inspector_stays_selectable(self):
        # Native dblclick word-select washes the whole frame; synthetic events cannot
        # trigger it, so assert the guard: user-select none on world/frames/captions,
        # while inspector text (hypothesis/rationale) stays selectable.
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/select_harness.html"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        r = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", r, r.get("error"))
        for k in ("world", "frame", "caption"):
            self.assertEqual(r[k], "none", r)
        self.assertNotEqual(r["inspector"], "none", r)


if __name__ == "__main__":
    unittest.main()

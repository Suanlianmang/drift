"""
tests/test_board_look.py — acceptance tests for t-034 (board look per mock B, g-009).

Headless-Chrome harness (skipped without Chrome). Never touches ~/.drift.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests.test_board_core import ZoomHarness


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class EntityDetailBoardLook(unittest.TestCase):
    """Entity detail has no back/header bar and has the zoom pill controls."""

    setUp = ZoomHarness.setUp
    _stop = ZoomHarness._stop

    def _run(self):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/detail_harness.html?capture=1"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_no_back_header_bar(self):
        r = self._run()
        self.assertGreaterEqual(r["board"], 1, r)
        self.assertEqual(r["backLink"], 0)
        self.assertEqual(r["boardHeader"], 0)
        self.assertNotIn("Back to", r["text"])

    def test_zoom_pill_controls(self):
        r = self._run()
        for label in ("Fit", "100%", "+"):
            self.assertIn(label, r["buttons"])
        self.assertTrue(any(b in ("-", "−", "–") for b in r["buttons"]), r["buttons"])
        self.assertIn("Tidy", r["buttons"])  # g-016 (t-042): the pill gains Tidy


if __name__ == "__main__":
    unittest.main()

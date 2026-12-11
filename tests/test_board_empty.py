"""
tests/test_board_empty.py — a screen with 0 variants still shows its inspector
(name, status, notes, decision log) and a quiet empty note on the board (t-034).

Headless-Chrome harness (skipped without Chrome). Never touches ~/.drift.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests.test_board_core import ZoomHarness


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class EmptyBoard(unittest.TestCase):
    setUp = ZoomHarness.setUp
    _stop = ZoomHarness._stop

    def test_zero_variants_keeps_inspector(self):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/detail_empty_harness.html?capture=1"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        self.assertEqual(data["inspector"], 1, data)
        self.assertEqual(data["empty"], 1, data)
        for text in ("Home", "exploring", "Decision log"):
            self.assertIn(text, data["text"])


if __name__ == "__main__":
    unittest.main()

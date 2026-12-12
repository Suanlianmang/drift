"""
tests/test_board_fit_inspector.py — acceptance tests for t-043 (Fit vs inspector card).

Real canvas.js in headless Chrome at 1440x900 (skipped without Chrome, d-046).
Never touches ~/.drift or a real project.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests import test_board_core as _core


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class FitVsInspector(unittest.TestCase):
    setUp = _core.ZoomHarness.setUp
    _stop = _core.ZoomHarness._stop

    def _run(self, steps=1):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/fit_inspector_harness.html?steps={steps}"
        res = chrome.dump_dom(url, 1440, 900)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        r = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", r, r.get("error"))
        return r

    def test_fit_with_selection_keeps_frames_clear_of_inspector_card(self):
        # Acceptance 2: with a frame selected the card floats over the board; after
        # Fit no frame may sit under it or crowd it: a 4-step flow must leave at
        # least 32px clear (horizontal or vertical separation) from the card.
        r = self._run(4)
        self.assertEqual(r["sel"]["hits"], [False] * 4, r["sel"])
        self.assertGreaterEqual(min(r["sel"]["gaps"]), 32, r["sel"])

    def test_fit_without_inspector_card_fills_viewport(self):
        # Acceptance 3: nothing selected -> no card shown -> Fit centres the frames
        # in the whole board (no permanent dead strip where the card would be).
        r = self._run()["none"]
        self.assertAlmostEqual(r["frameCentre"], r["boardCentre"], delta=20, msg=r)


if __name__ == "__main__":
    unittest.main()

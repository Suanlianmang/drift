"""
tests/test_board_pill.py — acceptance tests for t-036 (top pill nav, g-015).

Headless-Chrome harness (skipped without Chrome). Never touches ~/.drift.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from tests import test_board_core

TABS = ["Elements", "Components", "Screens", "Flows"]


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class TopPill(unittest.TestCase):
    setUp = test_board_core.ZoomHarness.setUp
    _stop = test_board_core.ZoomHarness._stop

    def _run(self, mode):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/pill_harness.html?capture=1&mode={mode}"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_pill_tabs_in_order_on_list_and_board_without_old_nav(self):
        # One pill with Elements, Components, Screens, Flows (d-043) replaces the
        # flat topbar on lists and the board's "<- Screens" link (d-042).
        for mode in ("list", "board"):
            r = self._run(mode)
            self.assertEqual(r.get("tabOrder"), TABS, (mode, r))
            self.assertEqual(r["oldNav"], 0, (mode, r))

    def test_board_arrows_step_through_creation_order(self):
        # On Beta (middle of Alpha, Beta, Gamma by creation, served shuffled) next
        # goes to Gamma (id 3) and prev to Alpha (id 1); chevrons follow d-047.
        r = self._run("step")
        self.assertEqual(r.get("next"), "#/screen?id=3", r)
        self.assertEqual(r.get("prev"), "#/screen?id=1", r)

    def test_slash_opens_find_unless_text_field_focused(self):
        # "/" opens Find via the global keymap; typing "/" in an input must not.
        self.assertGreaterEqual(self._run("find")["findOpen"], 1)
        self.assertEqual(self._run("findtext")["findOpen"], 0)


if __name__ == "__main__":
    unittest.main()

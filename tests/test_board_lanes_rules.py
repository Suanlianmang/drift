"""Rule tests for t-050 owner fixes: d-081 (screen frames at exact type size)
and the mock B lane extent (bands start at the lane origin and share one left edge).

Seeded random positions in a headless-Chrome harness (skipped without Chrome,
d-046). Scratch HTTP server over drift/ui and tests/js only; never touches ~/.drift.
"""

import html
import json
import re
import unittest

from drift.capture import chrome

from tests.test_board_lanes import _Harness

PAD = 60  # arrange.js LANE_PAD


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class LaneRules(_Harness):
    def _rules(self):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/lanes_rules_harness.html"
        res = chrome.dump_dom(url, extra=["--virtual-time-budget=15000"], timeout=60)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_lane_box_always_holds_its_origin_frame_and_only_grows_while_dragging(self):
        # For random saved positions (and the empty stub lane), the lane box holds
        # [0,W]x[0,H] plus the pad; during a random drag it never shrinks; after the
        # drop has settled it shrinks back but still holds that floor.
        cases = self._rules()["laneCases"]
        self.assertEqual(len(cases), 150)
        self.assertTrue(any(c["n"] == 0 for c in cases))
        for c in cases:
            self.assertTrue(c["afterSync"], c)
            self.assertTrue(c["grewOnly"], c)
            self.assertTrue(c["afterDrop"], c)

    def test_bands_share_one_left_edge_and_frames_are_exactly_their_type_size(self):
        # Whatever the saved x positions, every lane band starts at the same x, at or
        # left of the lane origin less the pad, and spans its type width; the labels
        # end in one column. Screen frames are exactly W x H even though the page is
        # 3000px tall (it scrolls inside, d-081).
        for c in self._rules()["boardCases"]:
            bands, types = c["bands"], c["types"]
            self.assertEqual(len(bands), len(types))
            lefts = {round(b["x0"], 3) for b in bands}
            self.assertEqual(len(lefts), 1, c)
            for b, t in zip(bands, types):
                self.assertLessEqual(b["x0"], -PAD)
                self.assertGreaterEqual(b["x1"], t["width"] + PAD)
                self.assertGreaterEqual(b["y1"] - b["y0"], t["height"] + 2 * PAD)
            rights = c["labelRights"]
            self.assertEqual(len(rights), len(types))
            self.assertLess(max(rights) - min(rights), 0.5, rights)
            for f in c["frames"]:
                self.assertEqual((f["w"], f["h"]), (f["typeW"], f["typeH"]), f)
                if f["iframeW"] is not None:
                    self.assertEqual((f["iframeW"], f["iframeH"]), (f"{f['typeW']}px", f"{f['typeH']}px"), f)


if __name__ == "__main__":
    unittest.main()

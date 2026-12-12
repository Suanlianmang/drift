"""Acceptance tests for t-050 (g-019): board lanes per screen type.

One DB/API test plus two headless-Chrome harness tests (skipped without
Chrome, d-046). Scratch projects only; never touches ~/.drift.
"""

import html
import http.server
import json
import re
import threading
import unittest
from pathlib import Path

from drift.capture import chrome
from drift.db import entities as entities_db
from drift.db import screen_types
from drift.db import variants as variants_db
from drift.server import api

from tests.testutil import DriftDBTestCase

REPO = Path(__file__).resolve().parent.parent
UI = REPO / "drift" / "ui"
HARNESS_DIR = Path(__file__).resolve().parent / "js"


class LanesPayload(DriftDBTestCase):
    def test_screen_payload_lists_every_type_in_order_with_its_variants(self):
        # Every type is a lane, even with no variant; variants land in exactly one lane,
        # in variant order; components and flows get no lanes.
        desktop = screen_types.resolve(None)
        mobile = screen_types.add("mobile", 375, 667)["id"]
        tablet = screen_types.add("tablet", 768, 1024)["id"]
        screen = entities_db.create_entity("screen", "Home")
        a = variants_db.create_variant("screen", screen["id"], "a.html", screen_type_id=mobile)["id"]
        b = variants_db.create_variant("screen", screen["id"], "b.html", screen_type_id=desktop)["id"]
        c = variants_db.create_variant("screen", screen["id"], "c.html", screen_type_id=mobile)["id"]
        for path in (f"/api/screens/{screen['id']}",):
            st, _, data = api.handle("GET", path, {}, b"")
            self.assertEqual(st, 200)
            lanes = json.loads(data)["lanes"]
            self.assertEqual(lanes, [
                {"type_id": desktop, "name": "desktop", "width": 1280, "height": 800, "variant_ids": [b]},
                {"type_id": mobile, "name": "mobile", "width": 375, "height": 667, "variant_ids": [a, c]},
                {"type_id": tablet, "name": "tablet", "width": 768, "height": 1024, "variant_ids": []},
            ])
        comp = entities_db.create_entity("component", "Btn")
        st, _, data = api.handle("GET", f"/api/components/{comp['id']}", {}, b"")
        self.assertNotIn("lanes", json.loads(data))


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class _Harness(unittest.TestCase):
    def setUp(self):
        ui, harness = UI, HARNESS_DIR

        class H(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                path = path.split("?")[0]
                if path.startswith("/ui/"):
                    return str(ui / path[len("/ui/"):])
                return str(harness / path.lstrip("/"))

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def _run(self, page):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/{page}"
        res = chrome.dump_dom(url, extra=["--virtual-time-budget=8000"])
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data


class StackLanesRules(_Harness):
    def test_stack_lanes_never_overlap_and_the_anchor_lane_stays(self):
        # 200 seeded cases: lane boxes never overlap, consecutive non-empty-or-not boxes are
        # exactly gap apart, the anchor lane keeps its top; inputs untouched; bad input throws.
        r = self._run("lanes_harness.html")
        self.assertEqual(r["gapConst"], 240)
        for c in r["cases"]:
            boxes, tops, k = c["boxes"], c["tops"], c["anchor"]
            self.assertEqual(len(tops), len(boxes))
            self.assertEqual(tops[k], c["anchorTop"])
            self.assertFalse(c["mutated"])
            y0 = [(b or {"y0": 0})["y0"] + t for b, t in zip(boxes, tops)]
            y1 = [(b or {"y1": 0})["y1"] + t for b, t in zip(boxes, tops)]
            for i in range(len(boxes) - 1):
                self.assertEqual(y0[i + 1] - y1[i], c["gap"], c)
        self.assertEqual(r["labels"], [
            ["desktop", "1280 × 800", "0 variants"],
            ["mobile", "375 × 667", "1 variant"],
            ["tablet", "768 × 1024", "3 variants"]])
        self.assertEqual(r["throws"], [True] * 5)


class BoardLanesInChrome(_Harness):
    def test_lanes_render_in_type_order_and_frames_take_the_type_width(self):
        # One lane per type top to bottom with label text; iframe width = type width;
        # the variant-less type shows one dashed empty frame at its size.
        r = self._run("lanes_board_harness.html")["rendered"]
        self.assertEqual(r["laneCount"], 3)
        self.assertEqual(r["laneTops"], sorted(r["laneTops"]))
        self.assertEqual(r["labels"], ["desktop 1280 × 800 2 variants",
                                       "mobile 375 × 667 1 variant",
                                       "tablet 768 × 1024 0 variants"])
        by = {f.get("caption"): f for f in r["frames"]}
        self.assertEqual((by["A"]["iframeW"], by["B"]["iframeW"], by["C"]["iframeW"]),
                         ("1280px", "1280px", "375px"))
        empties = [f for f in r["frames"] if f["empty"]]
        self.assertEqual([(f["w"], f["h"]) for f in empties], [(768, 1024)])
        self.assertIsNone(empties[0].get("caption"))  # d-080: text lives inside the frame only

    def test_drag_stays_in_its_lane_and_empty_frame_is_inert_and_unsaved(self):
        # Dragging a desktop frame through the mobile lane's space: no frame of another lane
        # overlaps it or changes x; empty frame: drag moves nothing and nothing is saved;
        # saved rows hold only real variant ids.
        d = self._run("lanes_board_harness.html")
        self.assertEqual([f["empty"] for f in d["emptyBefore"]].count(True), 1)  # the stub exists
        self.assertEqual(d["emptyWrites"], [])
        self.assertEqual(d["emptyBefore"], d["emptyAfter"])
        fr = d["afterDrag"]
        real = [f for f in fr if not f["empty"]]
        for i, p in enumerate(fr):
            for q in fr[i + 1:]:
                self.assertFalse(p["x0"] < q["x0"] + q["w"] and q["x0"] < p["x0"] + p["w"]
                                 and p["y0"] < q["y0"] + q["h"] and q["y0"] < p["y0"] + p["h"], (p, q))
        by = {f["caption"]: f for f in real}
        before = {f["caption"]: f for f in d["emptyAfter"] if not f["empty"]}
        self.assertEqual(by["C"]["x0"], before["C"]["x0"])  # mobile frame never pushed sideways
        puts = [w for w in d["dragWrites"] if w["m"] == "PUT"]
        self.assertTrue(puts)
        ids = sorted(r["variant_id"] for r in puts[-1]["body"]["positions"])
        self.assertEqual(ids, [1, 2, 3])  # whole set in one save, no empty frame


if __name__ == "__main__":
    unittest.main()

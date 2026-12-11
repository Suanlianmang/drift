"""
tests/test_tabs_boards.py — acceptance tests for t-040 (tab tile boards and flow steps, g-010).

Two pure-Python checks plus headless-Chrome harness pages (skipped without Chrome,
d-046). Never touches ~/.drift or a real project.
"""

import html
import json
import re
import unittest

from drift.capture import chrome
from drift.db import entities
from drift.server import api
from tests.test_board_core import ZoomHarness
from tests.testutil import DriftDBTestCase


class FlowLinkOrder(DriftDBTestCase):
    def test_flow_screens_follow_link_order_and_delete_unlinks(self):
        # Steps are ordered by link order, not by name; re-linking keeps the place;
        # DELETE link-screen carries a JSON body and unlinks (it answered 400 before).
        flow = entities.create_entity("flow", "Signup")
        ids = {n: entities.create_entity("screen", n)["id"] for n in ("Alpha", "Beta", "Checkout")}
        for n in ("Checkout", "Alpha", "Beta", "Checkout"):
            entities.link_flow_screen(flow["id"], ids[n])
        names = lambda: [s["name"] for s in entities.get_entity("flow", flow["id"])["screens"]]
        self.assertEqual(names(), ["Checkout", "Alpha", "Beta"])
        status, _, _ = api.handle("DELETE", f"/api/flows/{flow['id']}/link-screen", {},
                                  json.dumps({"screen_id": ids["Alpha"]}).encode())
        self.assertEqual(status, 200)
        self.assertEqual(names(), ["Checkout", "Beta"])


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class TabBoards(unittest.TestCase):
    setUp = ZoomHarness.setUp
    _stop = ZoomHarness._stop

    def _run(self, mode):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/tabs_harness.html?mode={mode}&capture=1"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_tiles_show_entities_and_click_opens_board(self):
        # Each entity is a tile (creation order) with name, variant count, review mark
        # and a no-variant placeholder; clicking a tile opens that entity's board.
        d = self._run("tiles")
        self.assertEqual(d["ids"], ["component:1", "component:2", "component:3"])
        self.assertEqual(d["titles"], ["Alpha", "Beta", "Gamma"])
        self.assertEqual(d["meta"], ["1 variant", "0 variants", "1 variant"])
        self.assertEqual(d["review"], [1, 0, 0])
        self.assertEqual(d["none"], 1)
        self.assertEqual(d["hash"], "#/component?id=3")
        # A tab with no entities shows the CLI command to create one, not a blank board.
        d = self._run("empty")
        self.assertEqual(d["tiles"], 0)
        self.assertEqual(d["hint"], ['drift flows add --name "Sign up"'])

    def test_overflow_menu_actions_reach_api(self):
        # Rename and delete from a tile's overflow menu call the entity API.
        d = self._run("menu")
        self.assertEqual(d["calls"][0], {"prompt": "Rename"})
        self.assertEqual(d["calls"][1], {"method": "PUT", "url": "/api/components/1", "body": {"name": "Renamed"}})
        self.assertEqual(d["calls"][2]["method"], "DELETE")
        self.assertEqual(d["calls"][2]["url"], "/api/components/1")

    def test_flow_board_orders_steps_with_connectors(self):
        # Steps run in link order (Checkout, Alpha, Beta), numbered from 1, joined by
        # one connector per adjacent pair.
        d = self._run("flow")
        self.assertEqual(d["steps"], [{"id": "3", "step": "1"}, {"id": "1", "step": "2"}, {"id": "2", "step": "3"}])
        self.assertEqual(d["nums"], ["1", "2", "3"])
        self.assertEqual(d["paths"], 2)


if __name__ == "__main__":
    unittest.main()

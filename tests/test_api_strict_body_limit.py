"""t-012: strict JSON body and ?limit validation in api.handle."""

import json

from drift.server import api
from tests.testutil import DriftDBTestCase


class StrictBody(DriftDBTestCase):
    def test_bad_json_bodies_return_400_and_empty_body_is_empty_dict(self):
        # A malformed/non-object body must not be silently treated as {} (would run action on defaults).
        for body in (b"{bad", b"[]", b'"x"', b"1", b"null", b"\xff"):
            status, _headers, payload = api.handle("POST", "/api/screens", {}, body)
            self.assertEqual(status, 400, body)
            self.assertIn("error", json.loads(payload))
        self.assertEqual(api._parse_body(b""), {})


class LimitValidation(DriftDBTestCase):
    def test_combos_limit_validated(self):
        # Bad ?limit must be a 400, not an escaping ValueError or a silent negative slice.
        for bad in ("abc", "-1", "0"):
            status, _h, payload = api.handle("GET", "/api/colors/combos", {"limit": [bad]}, b"")
            self.assertEqual(status, 400, bad)
            self.assertIn("error", json.loads(payload))
        self.assertEqual(api.handle("GET", "/api/colors/combos", {"limit": ["2"]}, b"")[0], 200)
        self.assertEqual(api.handle("GET", "/api/colors/combos", {}, b"")[0], 200)

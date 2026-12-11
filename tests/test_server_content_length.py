"""t-011: Content-Length guard before body read."""

import json
import unittest

from drift.server import app
from tests.serverutil import ServerCase


class ContentLengthUnit(unittest.TestCase):
    def test_content_length_error_classification(self):
        # Boundary: exactly the cap is fine, cap+1 is 413, junk/negative is 400, absent is empty body.
        cap = app._MAX_BODY_BYTES
        self.assertEqual(cap, 32 * 1024 * 1024)
        for ok in (None, "", "0", "10", str(cap)):
            self.assertIsNone(app._content_length_error(ok), ok)
        self.assertEqual(app._content_length_error("abc"), (400, "invalid Content-Length"))
        self.assertEqual(app._content_length_error("-1"), (400, "invalid Content-Length"))
        self.assertEqual(app._content_length_error(str(cap + 1)), (413, "request body too large"))


class ContentLengthSocket(ServerCase):
    def test_bad_lengths_rejected_before_body_read_valid_and_missing_still_work(self):
        # Oversized/garbage Content-Length must be answered without waiting for a body (no memory DoS).
        cap = app._MAX_BODY_BYTES
        for path in ("/api/screens", "/variants/screen/1/screenshot"):
            for raw, want in (("abc", 400), ("-5", 400), (str(cap + 1), 413)):
                # No body is sent: a server that tried to read would block until client timeout.
                status, payload = self.request("POST", path, content_length=raw)
                self.assertEqual(status, want, (path, raw))
                self.assertIn("error", json.loads(payload))
        # Valid JSON body creates; missing Content-Length means empty body (no hang, no 413).
        body = json.dumps({"name": "home"}).encode()
        status, _ = self.request("POST", "/api/screens", body=body)
        self.assertLess(status, 300)
        status, payload = self.request("POST", "/api/screens", content_length=None)
        self.assertNotEqual(status, 413)
        self.assertNotIn("Content-Length", payload.decode())

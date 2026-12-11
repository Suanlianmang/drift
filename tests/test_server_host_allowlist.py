"""t-009: Host allowlist on every request."""

import json

import unittest

from drift.server import app
from tests.serverutil import ServerCase


class HostAllowedUnit(unittest.TestCase):
    def test_host_allowed_exact_loopback_with_matching_port(self):
        # Only the three loopback names with the bound port pass; case-insensitive host.
        self.assertTrue(app._host_allowed("localhost:8000", 8000))
        self.assertTrue(app._host_allowed("LocalHost:8000", 8000))
        self.assertTrue(app._host_allowed("127.0.0.1:8000", 8000))
        self.assertTrue(app._host_allowed("[::1]:8000", 8000))
        for bad in (None, "", "localhost", "localhost:8001", "evil.example:8000", "127.0.0.1.evil:8000"):
            self.assertFalse(app._host_allowed(bad, 8000), bad)


class HostAllowlistSocket(ServerCase):
    def test_loopback_hosts_reach_the_handler(self):
        # Legit browser Host values must not be blocked, or the UI breaks.
        for host in (f"localhost:{self.port}", f"127.0.0.1:{self.port}", f"[::1]:{self.port}"):
            status, _ = self.request("GET", "/api/status", host=host)
            self.assertEqual(status, 200, host)

    def test_bad_host_rejected_403_json_on_every_method(self):
        # DNS-rebinding defence: foreign/wrong-port/portless/missing Host -> 403 for GET and POST.
        bad_hosts = (f"evil.example:{self.port}", f"localhost:{self.port + 1}", "localhost", None)
        for host in bad_hosts:
            for method, path, body in (("GET", "/api/status", b""), ("GET", "/", b""),
                                       ("POST", "/api/screens", b'{"name": "x"}')):
                status, payload = self.request(method, path, host=host, body=body)
                self.assertEqual(status, 403, (host, method, path))
                self.assertEqual(json.loads(payload), {"error": "host not allowed"})

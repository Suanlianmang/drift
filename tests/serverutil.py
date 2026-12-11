"""
tests/serverutil.py — real DriftHandler server on an ephemeral port.

ServerCase starts ThreadingHTTPServer(("127.0.0.1", 0), DriftHandler) on a
thread against the scratch project from DriftDBTestCase. Requests go over a
raw socket so tests control Host, Origin and Content-Length exactly.
"""

import threading
from http.server import ThreadingHTTPServer
import socket

from drift.server.app import DriftHandler
from tests.testutil import DriftDBTestCase


class ServerCase(DriftDBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), DriftHandler)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method: str, path: str, *, host="default", headers=None,
                body: bytes = b"", content_length="auto") -> tuple[int, bytes]:
        """Send one request, return (status, body bytes).

        host="default" -> 127.0.0.1:<port>; host=None -> no Host header.
        content_length="auto" -> len(body) when body else omitted; None -> omitted;
        any str -> sent verbatim (body still sent as given).
        """
        if host == "default":
            host = f"127.0.0.1:{self.port}"
        lines = [f"{method} {path} HTTP/1.0"]
        if host is not None:
            lines.append(f"Host: {host}")
        for key, value in (headers or {}).items():
            lines.append(f"{key}: {value}")
        if content_length == "auto":
            content_length = str(len(body)) if body else None
        if content_length is not None:
            lines.append(f"Content-Length: {content_length}")
        raw = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(raw)
            chunks = []
            while True:
                try:
                    data = sock.recv(65536)
                except (ConnectionResetError, socket.timeout):
                    break
                if not data:
                    break
                chunks.append(data)
        resp = b"".join(chunks)
        head, _, payload = resp.partition(b"\r\n\r\n")
        return int(head.split(b" ", 2)[1]), payload

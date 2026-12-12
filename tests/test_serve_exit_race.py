"""Regression tests for t-046: serve() exit must not unlink a newer server's files."""
import json
import os
import shutil
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from drift import paths
from drift.server import app, liveness


class _FakeHttpd:
    server_address = ("127.0.0.1", 7842)

    def __init__(self, on_serve=None, on_close=None):
        self._on_serve = on_serve
        self._on_close = on_close

    def serve_forever(self):
        if self._on_serve:
            self._on_serve()

    def server_close(self):
        if self._on_close:
            self._on_close()


class ServeExitRaceTest(unittest.TestCase):
    def setUp(self):
        scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        self.addCleanup(paths.configure, paths.DRIFT_DIR.parent)
        paths.configure(scratch)
        (scratch / ".drift").mkdir(exist_ok=True)
        self.handlers = {}
        self.b_fd = None

    def _run_serve(self, httpd):
        def capture(sig, handler):
            self.handlers[sig] = handler
        with mock.patch.object(app, "_bind_first_free", return_value=httpd), \
                mock.patch("drift.cli.cmd_quality.run_scan"), \
                mock.patch.object(app.signal, "signal", side_effect=capture):
            app.serve("127.0.0.1", 0)

    def _start_b(self):
        # Server B takes the lock after A freed the port, before A's cleanup ends.
        self.b_fd = liveness.acquire_server_lock()
        self.assertIsNotNone(self.b_fd)
        self.addCleanup(os.close, self.b_fd)
        paths.SERVER_INFO_FILE.write_text(json.dumps({"pid": os.getpid(), "port": 7843}))

    def test_signaled_exit_keeps_newer_server_files(self):
        def sigterm():
            self.handlers[signal.SIGTERM](signal.SIGTERM, None)
        httpd = _FakeHttpd(on_serve=sigterm, on_close=self._start_b)
        with self.assertRaises(SystemExit):
            self._run_serve(httpd)
        self.assertTrue(paths.PID_FILE.exists())
        self.assertTrue(paths.SERVER_INFO_FILE.exists())
        self.assertIsNotNone(liveness.live_server())

    def test_own_exit_removes_own_files(self):
        for name, how in (
            ("sigterm", lambda s: s.handlers[signal.SIGTERM](signal.SIGTERM, None)),
            ("sigint", lambda s: s.handlers[signal.SIGINT](signal.SIGINT, None)),
            ("normal", lambda s: None),
        ):
            with self.subTest(name):
                httpd = _FakeHttpd(on_serve=lambda how=how: how(self))
                if name == "normal":
                    self._run_serve(httpd)
                else:
                    with self.assertRaises(SystemExit):
                        self._run_serve(httpd)
                self.assertFalse(paths.PID_FILE.exists())
                self.assertFalse(paths.SERVER_INFO_FILE.exists())


if __name__ == "__main__":
    unittest.main()

"""Acceptance test for t-014: serve() leaves server-file cleanup to its finally block."""
import atexit
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from drift import paths
from drift.server import app


class _FakeHttpd:
    server_address = ("127.0.0.1", 0)

    def serve_forever(self):
        return

    def server_close(self):
        return


class ServeNoAtexitTest(unittest.TestCase):
    def test_serve_registers_no_atexit_handler(self):
        # An atexit unlink runs after the lock fd closes, so it can delete a
        # newer server's files (race). serve() must register none.
        scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        self.addCleanup(paths.configure, paths.DRIFT_DIR.parent)
        paths.configure(scratch)
        (scratch / ".drift").mkdir(exist_ok=True)
        with mock.patch.object(atexit, "register") as register, \
                mock.patch.object(app, "_bind_first_free", return_value=_FakeHttpd()), \
                mock.patch("drift.cli.cmd_quality.run_scan"), \
                mock.patch.object(app.signal, "signal"):
            app.serve("127.0.0.1", 0)
        register.assert_not_called()


if __name__ == "__main__":
    unittest.main()

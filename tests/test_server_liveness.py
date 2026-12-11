"""t-003: per-project server files and the flock liveness helper."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from drift import paths

_HOLDER = (
    "import fcntl, os, sys\n"
    "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
    "os.write(fd, sys.argv[2].encode())\n"
    "print('READY', flush=True)\n"
    "sys.stdin.read()\n"
)


class _ScratchCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.mkdtemp(prefix="drift-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.project = Path(tmp).resolve()
        paths.configure(self.project)
        paths.DRIFT_DIR.mkdir(parents=True)

    def hold_lock(self, pid_text: str) -> None:
        """Child process holds flock on server.pid until the test ends."""
        child = subprocess.Popen(
            [sys.executable, "-c", _HOLDER, str(paths.PID_FILE), pid_text],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.stdin.close)
        self.assertEqual(child.stdout.readline().strip(), "READY")


class ServerFilePathsTest(_ScratchCase):
    def test_server_files_live_in_project_drift_dir(self) -> None:
        # Per-project files (d-007): configure() must repoint them, else two projects share one server.
        self.assertEqual(paths.PID_FILE, self.project / ".drift" / "server.pid")
        self.assertEqual(paths.SERVER_INFO_FILE, self.project / ".drift" / "server.json")


class LiveServerTest(_ScratchCase):
    def test_lock_holder_is_live_and_files_untouched(self) -> None:
        # A real lock holder means live; the probe must never delete a live server's files.
        from drift.server.liveness import live_server
        self.hold_lock("4242")
        paths.SERVER_INFO_FILE.write_text(json.dumps({"pid": 4242, "port": 7842}))
        found = live_server()
        self.assertEqual(tuple(found), (4242, 7842))
        self.assertTrue(paths.PID_FILE.exists())
        self.assertTrue(paths.SERVER_INFO_FILE.exists())

    def test_no_holder_reports_none_and_cleans_stale_files(self) -> None:
        # Crashed server leaves files but no lock: must report not-live and clear them so restart works.
        from drift.server.liveness import live_server
        paths.PID_FILE.write_text("4242")
        paths.SERVER_INFO_FILE.write_text(json.dumps({"pid": 4242, "port": 7842}))
        self.assertIsNone(live_server())
        self.assertFalse(paths.PID_FILE.exists())
        self.assertFalse(paths.SERVER_INFO_FILE.exists())

    def test_holder_without_server_json_has_port_none(self) -> None:
        # Server locked but not yet written server.json (d-008): live with unknown port, not a crash.
        from drift.server.liveness import live_server
        self.hold_lock("4242")
        found = live_server()
        self.assertEqual(tuple(found), (4242, None))


if __name__ == "__main__":
    unittest.main()

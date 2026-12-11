"""t-006: serve() binds first, auto-picks a free port, holds the pid lock, per-project files."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_SERVE = (
    "from pathlib import Path\n"
    "from drift import paths\n"
    "paths.configure(Path.cwd())\n"
    "from drift.server.app import serve\n"
    "serve('127.0.0.1', int(__import__('sys').argv[1]))\n"
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _ServeCase(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.mkdtemp(prefix="drift-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        self.env = dict(os.environ, HOME=home, PYTHONPATH=str(REPO))

    def new_project(self) -> Path:
        tmp = tempfile.mkdtemp(prefix="drift-proj-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        subprocess.run([sys.executable, "-m", "drift.cli", "init"], cwd=tmp,
                       env=self.env, check=True, capture_output=True)
        return Path(tmp)

    def spawn(self, project: Path, start: int) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", _SERVE, str(start)], cwd=project,
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        self.addCleanup(self.stop, proc)
        return proc

    def stop(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()

    def wait_info(self, project: Path, proc: subprocess.Popen) -> dict:
        """Wait for server.json to be readable; fail fast if the process died."""
        info_file = project / ".drift" / "server.json"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail(f"serve exited {proc.returncode}: {proc.stderr.read()[-400:]}")
            try:
                return json.loads(info_file.read_text())
            except (FileNotFoundError, ValueError):
                time.sleep(0.1)
        self.fail("server.json never appeared")


class ServeStartupTest(_ServeCase):
    def test_two_projects_serve_at_once_each_on_own_port(self) -> None:
        # Per-project servers must coexist: same start port, so the second must auto-pick the next free one.
        start = _free_port()
        a, b = self.new_project(), self.new_project()
        proc_a = self.spawn(a, start)
        info_a = self.wait_info(a, proc_a)
        proc_b = self.spawn(b, start)
        info_b = self.wait_info(b, proc_b)
        self.assertNotEqual(info_a["port"], info_b["port"])
        self.assertEqual(info_a["port"], start)
        for info in (info_a, info_b):
            with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/", timeout=5) as res:
                self.assertEqual(res.status, 200)
        self.assertEqual(info_a["root"], str(a.resolve()))
        self.assertEqual(info_b["root"], str(b.resolve()))
        for proc, project in ((proc_a, a), (proc_b, b)):
            proc.send_signal(signal.SIGTERM)
            proc.wait(10)
            self.assertFalse((project / ".drift" / "server.json").exists())
            self.assertFalse((project / ".drift" / "server.pid").exists())

    def test_busy_start_port_is_skipped_and_reported(self) -> None:
        # A foreign server on the start port (e.g. 7842) must not stop us: use next free port, print and store it.
        blocker = socket.socket()
        self.addCleanup(blocker.close)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        start = blocker.getsockname()[1]
        project = self.new_project()
        proc = self.spawn(project, start)
        info = self.wait_info(project, proc)
        self.assertGreater(info["port"], start)
        self.assertEqual(info["pid"], proc.pid)
        pid_text = (project / ".drift" / "server.pid").read_text().strip()
        self.assertEqual(pid_text, str(proc.pid))
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        self.assertIn(f"http://127.0.0.1:{info['port']}", out)

    def test_second_serve_in_same_project_refuses_and_keeps_first(self) -> None:
        # The pid lock is the single-instance guard; a loser must exit without deleting the live server's files.
        project = self.new_project()
        first = self.spawn(project, _free_port())
        before = self.wait_info(project, first)
        second = self.spawn(project, before["port"])
        self.assertNotEqual(second.wait(20), 0)
        self.assertIn("already running", second.stderr.read())
        self.assertEqual(self.wait_info(project, first), before)
        self.assertTrue((project / ".drift" / "server.pid").exists())

    def test_bind_failure_leaves_no_server_files(self) -> None:
        # All candidate ports busy: exit non-zero with a bind message and no stale server.pid/server.json (d-008).
        start = _free_port()
        socks = []
        for port in range(start, start + 20):
            s = socket.socket()
            self.addCleanup(s.close)
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                self.skipTest("could not occupy 20 consecutive ports")
            s.listen()
            socks.append(s)
        project = self.new_project()
        proc = self.spawn(project, start)
        self.assertNotEqual(proc.wait(20), 0)
        self.assertIn("could not bind", proc.stderr.read())
        self.assertFalse((project / ".drift" / "server.json").exists())
        self.assertFalse((project / ".drift" / "server.pid").exists())


if __name__ == "__main__":
    unittest.main()

"""
tests/test_context_since.py — the "since last context" block of `drift context`.

Real CLI subprocesses in a temp project (never ~/.drift or a real .drift/); the board verdict goes
through the HTTP API of a real `drift serve`. Flow: first context has no block; then a board verdict,
a hand-edited design file, a new variant and an element param edit; the second context lists each;
the third, right after, says no changes.

Table rows are compared by id watermark, so a change in the same second as a context run still shows
next time (checked at the end). File mtimes are compared by time with one-second resolution, so the
test sleeps past a second boundary before editing the design file.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ContextSince(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.server = None
        self.addCleanup(self._kill_server)
        self.design = self.project / ".drift" / "design"

    def _kill_server(self):
        if self.server is not None and self.server.poll() is None:
            self.server.kill()
            self.server.wait(timeout=10)

    def drift(self, *args):
        env = dict(os.environ, PYTHONPATH=str(REPO))
        res = subprocess.run([sys.executable, "-m", "drift.cli", *args], cwd=self.project,
                             capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(res.returncode, 0, f"drift {args} failed:\n{res.stdout}\n{res.stderr}")
        return res.stdout

    def start_server(self):
        env = dict(os.environ, PYTHONPATH=str(REPO))
        self.server = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(_free_port())],
            cwd=self.project, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.assertIsNone(self.server.poll(), "server exited before it was running")
            res = subprocess.run([sys.executable, "-m", "drift.cli", "--json", "serve", "--status"],
                                 cwd=self.project, capture_output=True, text=True, timeout=60, env=env)
            info = json.loads(res.stdout or "{}")
            if info.get("state") == "running":
                return f"http://127.0.0.1:{info['port']}"
            time.sleep(0.2)
        self.fail("server never reported state running")

    def test_block_lists_changes_then_goes_quiet(self):
        self.drift("init")
        self.drift("screen-type", "add", "phone", "375x667")
        (self.design / "a.html").write_text('<!DOCTYPE html><button data-drift="button/primary">x</button>')
        (self.design / "b.html").write_text("<!DOCTYPE html><p>b</p>")
        self.drift("screens", "add", "--name", "S", "--file", "a.html", "--screen-type", "phone")
        base = self.start_server()

        self.assertIsNone(json.loads(self.drift("--json", "context", "--type", "screen", "--id", "1"))["since"])
        self.assertNotIn("ince last context", self.drift("context"))

        time.sleep(2.1)
        request = urllib.request.Request(
            base + "/api/variants/1/verdict", method="POST",
            data=json.dumps({"outcome": "rejected", "note": "too dense"}).encode(),
            headers={"Content-Type": "application/json"})
        self.assertEqual(urllib.request.urlopen(request, timeout=10).status, 201)
        (self.design / "a.html").write_text('<!DOCTYPE html><button data-drift="button/primary">edited</button>')
        self.drift("add-variant", "--type", "screen", "--id", "1", "--file", "b.html",
                   "--label", "v2", "--screen-type", "phone")
        self.drift("elements", "set", "--key", "button/primary", "--param", "radius", "--value", "4px")

        second = self.drift("context", "--type", "screen", "--id", "1")
        self.assertIn("SINCE LAST CONTEXT (", second)
        self.assertIn('verdict  v1: dropped — "too dense"', second)
        self.assertIn("added    #2 b.html  [v2]", second)
        self.assertIn("a.html edited outside drift", second)
        self.assertIn("button/primary  radius set to 4px", second)
        self.assertLess(second.index("SINCE LAST CONTEXT"), second.index("HYPOTHESIS" if "HYPOTHESIS" in second else "Status:"))

        time.sleep(1.1)
        third = self.drift("context", "--type", "screen", "--id", "1")
        self.assertIn("Since last context: no changes.", third)
        self.assertNotIn("SINCE LAST CONTEXT", third)

        # Same second as the context run just above: ids, not clock time, decide what is new.
        request = urllib.request.Request(
            base + "/api/variants/2/verdict", method="POST",
            data=json.dumps({"outcome": "accepted", "note": "same second"}).encode(),
            headers={"Content-Type": "application/json"})
        self.assertEqual(urllib.request.urlopen(request, timeout=10).status, 201)
        fourth = self.drift("context", "--type", "screen", "--id", "1")
        self.assertIn('v2: kept — "same second"', fourth)
        self.assertIn("no changes", self.drift("context", "--type", "screen", "--id", "1"))

        project_wide = self.drift("context")
        self.assertIn("SINCE LAST CONTEXT (", project_wide)
        self.assertIn("screen #1 S  verdict", project_wide)
        self.assertIn("button/primary  radius set to 4px", project_wide)
        self.assertIn("Since last context: no changes.", self.drift("context"))


if __name__ == "__main__":
    unittest.main()

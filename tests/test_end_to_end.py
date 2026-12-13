"""
tests/test_end_to_end.py — one real run of the CLI, start to finish.

Every step is a subprocess of `python -m drift.cli` inside a fresh scratch
project dir (never ~/.drift or a real project): init -> add a screen type ->
add a screen -> serve -> fetch the design over HTTP -> screenshot -> read the
result back -> stop the server. The screenshot is real headless Chromium.
"""

import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CMD_TIMEOUT = 60  # seconds; the screenshot launches a browser
SERVER_TIMEOUT = 15  # seconds to wait for serve to report "running" / to exit

LOGIN_HTML = (
    "<!DOCTYPE html><html><head><style>"
    "body{margin:0;background:#fff}"
    ".box{width:200px;height:100px;background:#c00}"
    '</style></head><body><div class="box" data-drift="hero">hi</div></body></html>'
)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _png_size(path):
    """(width, height) from the IHDR chunk: 8-byte signature, then length+type, then w,h."""
    head = Path(path).read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    assert head[12:16] == b"IHDR"
    return struct.unpack(">II", head[16:24])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.server = None
        self.addCleanup(self._kill_server)

    def _kill_server(self):
        if self.server is not None and self.server.poll() is None:
            self.server.kill()
            self.server.wait(timeout=10)

    def drift(self, *args, ok=(0,)):
        """Run the real CLI in the scratch project; fail loudly on an unexpected exit code."""
        res = subprocess.run(
            [sys.executable, "-m", "drift.cli", *args],
            cwd=self.project,
            capture_output=True,
            text=True,
            timeout=CMD_TIMEOUT,
            env=self._env(),
        )
        self.assertIn(res.returncode, ok, f"drift {args} failed:\n{res.stdout}\n{res.stderr}")
        return res.stdout

    def _env(self):
        import os

        env = dict(os.environ)
        # Scratch cwd is outside the repo, so make the package importable.
        env["PYTHONPATH"] = str(REPO) + (
            ":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        return env

    def _wait_running(self):
        deadline = time.monotonic() + SERVER_TIMEOUT
        while time.monotonic() < deadline:
            self.assertIsNone(self.server.poll(), "server exited before it was running")
            info = json.loads(self.drift("--json", "serve", "--status", ok=(0, 1)))
            if info.get("state") == "running":
                return info
            time.sleep(0.2)
        self.fail("server never reported state running")

    def test_init_add_screen_serve_screenshot(self):
        # init: project skeleton exists.
        out = self.drift("init")
        self.assertIn("Initialized", out)
        dot = self.project / ".drift"
        for name in ("design.db", "design", "screenshots", "system.md"):
            self.assertTrue((dot / name).exists(), name)

        # screen type + design file + screen. `screens add` does not copy the
        # file, so it is written straight into .drift/design/.
        self.assertIn("Added screen type phone 375x667", self.drift("screen-type", "add", "phone", "375x667"))
        (dot / "design" / "login.html").write_text(LOGIN_HTML)
        out = self.drift("screens", "add", "--name", "Login", "--file", "login.html", "--screen-type", "phone")
        self.assertIn("Created screen #1: Login", out)

        # serve: blocks, so run it as a child and wait for status "running".
        self.server = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(_free_port())],
            cwd=self.project,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self._env(),
        )
        info = self._wait_running()
        base = f"http://127.0.0.1:{info['port']}"

        # The server injects the elements stylesheet into served designs.
        with urllib.request.urlopen(f"{base}/design/login.html", timeout=10) as r:
            self.assertEqual(r.status, 200)
            body = r.read().decode()
            self.assertIn("no-cache", r.headers["Cache-Control"])
        self.assertIn("/drift/elements.css", body)
        self.assertIn('data-drift="hero"', body)

        # UI assets must revalidate on every load, or an update shows a stale UI.
        with urllib.request.urlopen(f"{base}/ui/js/main.js", timeout=10) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("no-cache", r.headers["Cache-Control"])

        # screenshot: file saved at the screen type's exact size.
        out = self.drift("screenshot", "--type", "screen", "--id", "1")
        self.assertIn("Screenshot saved:", out)
        self.assertIn("lint:", out)
        png = dot / "screenshots" / "variant_1.png"
        self.assertTrue(png.is_file())
        self.assertEqual(_png_size(png), (375, 667))

        # stop: server exits cleanly and status flips to stopped.
        self.assertIn("Stopped drift server", self.drift("serve", "--stop"))
        self.server.wait(timeout=SERVER_TIMEOUT)
        status = json.loads(self.drift("--json", "serve", "--status", ok=(0, 1)))
        self.assertEqual(status["state"], "stopped")

    def _request(self, method, url, body):
        req = urllib.request.Request(
            url, method=method, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_version_flag_outside_a_project(self):
        from importlib import metadata

        out = self.drift("--version")
        self.assertEqual(out, f"drift {metadata.version('drift')}\n")
        self.assertFalse((self.project / ".drift").exists())

    def test_list_order_saved_and_validated(self):
        self.drift("init")
        for name in ("One", "Two", "Three"):
            self.drift("screens", "add", "--name", name)
        self.server = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(_free_port())],
            cwd=self.project, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self._env(),
        )
        base = f"http://127.0.0.1:{self._wait_running()['port']}"

        def names():
            with urllib.request.urlopen(f"{base}/api/screens", timeout=10) as r:
                return [s["name"] for s in json.loads(r.read())]

        self.assertEqual(names(), ["One", "Two", "Three"])
        status, body = self._request("PUT", f"{base}/api/screens/order", {"ids": [3, 2, 1]})
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertEqual(names(), ["Three", "Two", "One"])
        self.assertEqual(json.loads(self.drift("--json", "tree"))["screens"][0]["name"], "Three")

        # A new screen has no sort_order yet, so it appends after the ordered ones.
        self.drift("screens", "add", "--name", "Four")
        self.assertEqual(names(), ["Three", "Two", "One", "Four"])

        for bad in ({"ids": [1, 2]}, {"ids": [1, 1, 2, 3, 4]}, {"ids": [1, 2, 3, 99]}, {"ids": "x"}, {}):
            status, _ = self._request("PUT", f"{base}/api/screens/order", bad)
            self.assertEqual(status, 400, bad)
        self.assertEqual(names(), ["Three", "Two", "One", "Four"])
        status, _ = self._request("PUT", f"{base}/api/bogus/order", {"ids": []})
        self.assertEqual(status, 404)

        self.drift("serve", "--stop")
        self.server.wait(timeout=SERVER_TIMEOUT)


if __name__ == "__main__":
    unittest.main()

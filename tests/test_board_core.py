"""
tests/test_board_core.py — acceptance tests for t-031 (variant board core, g-009).

Pure-Python checks plus one headless-Chrome harness (skipped without Chrome,
d-046). No Node (d-044). Never touches ~/.drift or a real project.
"""

import functools
import html
import http.server
import json
import re
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from drift.capture import chrome
from drift.server import sse

REPO = Path(__file__).resolve().parent.parent
UI = REPO / "drift" / "ui"
HARNESS_DIR = Path(__file__).resolve().parent / "js"


class DumpDomArgv(unittest.TestCase):
    def test_dump_dom_spawns_dump_mode_and_run_chrome_unchanged(self):
        # dump_dom must ask Chrome for the DOM (not a screenshot) with a virtual-time
        # budget so module scripts finish; run_chrome keeps its screenshot argv.
        seen = []

        def fake_run(cmd, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "<html></html>", "")

        with patch.object(chrome, "find_chrome", return_value="/fake/chrome"), \
                patch.object(chrome.subprocess, "run", fake_run):
            res = chrome.dump_dom("http://127.0.0.1:1/x.html")
            chrome.run_chrome("http://127.0.0.1:1/x.html", Path("/tmp/o.png"), 800, 600)
        dump, shot = seen
        self.assertEqual(res.stdout, "<html></html>")
        self.assertIn("--dump-dom", dump)
        self.assertIn("--virtual-time-budget=5000", dump)
        self.assertFalse(any(a.startswith("--screenshot") for a in dump))
        self.assertIn("--screenshot=/tmp/o.png", shot)
        self.assertNotIn("--dump-dom", shot)


class ChangedFiles(unittest.TestCase):
    def test_changed_files_and_design_message(self):
        # The watcher payload: added/removed/modified paths relative to the design
        # dir, posix, sorted; equal scans give nothing; message is design:+JSON.
        root = Path("/p/design")
        old = {"/p/design/a.html": 1.0, "/p/design/sub/b.html": 1.0, "/p/design/gone.html": 1.0}
        new = {"/p/design/a.html": 2.0, "/p/design/sub/b.html": 1.0, "/p/design/sub/new.html": 3.0}
        self.assertEqual(sse.changed_files(old, new, root),
                         ["a.html", "gone.html", "sub/new.html"])
        self.assertEqual(sse.changed_files(new, dict(new), root), [])
        self.assertEqual(sse.design_message(["a.html", "sub/b.html"]),
                         'design:["a.html", "sub/b.html"]')


class BoardSourceRules(unittest.TestCase):
    def test_css_tokens_and_forbidden_patterns(self):
        # 420 ms + curve single-sourced in tokens.css (d-034); no will-change in
        # drift/ui; board never reloads the page or uses sessionStorage (d-045).
        tokens = (UI / "css" / "tokens.css").read_text()
        self.assertRegex(tokens, r"--board-zoom-ms:\s*420ms")
        self.assertRegex(tokens, r"--board-zoom-ease:\s*cubic-bezier\(0\.25,\s*0\.1,\s*0\.25,\s*1\)")
        for p in UI.rglob("*"):
            if p.is_file() and p.suffix in {".css", ".js", ".html"}:
                self.assertNotIn("will-change", p.read_text(), str(p))
        board = UI / "js" / "board" / "board.js"
        self.assertTrue(board.is_file(), "board.js missing")
        src = board.read_text()
        self.assertNotIn("location.reload", src)
        self.assertNotIn("sessionStorage", src)


def _bezier_ref(x1, y1, x2, y2, p):
    """Independent reference: bisection on the Bezier x(t)."""
    def pt(a, b, t):
        return 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t * t * b + t ** 3
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if pt(x1, x2, mid) < p:
            lo = mid
        else:
            hi = mid
    return pt(y1, y2, (lo + hi) / 2)


@unittest.skipUnless(chrome.find_chrome(), "Chrome not installed")
class ZoomHarness(unittest.TestCase):
    def setUp(self):
        ui, harness = UI, HARNESS_DIR

        class H(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                path = path.split("?")[0]
                if path.startswith("/ui/"):
                    return str(ui / path[len("/ui/"):])
                return str(harness / path.lstrip("/"))

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def _run(self):
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/zoom_harness.html"
        res = chrome.dump_dom(url)
        m = re.search(r'<pre id="result">(.*?)</pre>', res.stdout, re.S)
        self.assertIsNotNone(m, res.stdout[:300])
        data = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", data, data.get("error"))
        return data

    def test_zoom_sse_and_keys_modules_in_chrome(self):
        # Pure math, SSE parsing and keymap guard evaluated by real Chrome modules;
        # asserted here against independently computed values.
        r = self._run()
        for p, v in r["ease"]:
            want = 0.0 if p <= 0 else 1.0 if p >= 1 else _bezier_ref(0.25, 0.1, 0.25, 1, p)
            self.assertAlmostEqual(v, want, places=5)
        for p, v in r["lin"]:
            self.assertAlmostEqual(v, p, places=5)
        self.assertEqual(r["parseBezier"], [0.25, 0.1, 0.25, 1])
        self.assertEqual(r["parseMs"], [420, 420])
        self.assertEqual(r["parseThrows"], [True, True])
        s = min(904 / 1440, 604 / 900)
        fb = r["fitBig"]
        self.assertAlmostEqual(fb["s"], s, places=6)
        self.assertAlmostEqual(fb["x"], 500 - 720 * s, places=6)
        self.assertAlmostEqual(fb["y"], 350 - 450 * s, places=6)
        fs = r["fitSmall"]
        self.assertAlmostEqual(fs["s"], 1, places=6)
        self.assertAlmostEqual(fs["x"], 500 - 200, places=6)
        self.assertAlmostEqual(fs["y"], 350 - 150, places=6)
        self.assertEqual(r["centreRect"], {"x": 500 - 720, "y": 350 - 450, "s": 1})
        # null rect: world point under viewport centre ((500-10)/0.5, (350-20)/0.5) stays
        self.assertEqual(r["centreNull"], {"x": 500 - 980, "y": 350 - 660, "s": 1})
        z = r["zoom"]
        self.assertAlmostEqual(z["s"], 0.75, places=6)
        self.assertAlmostEqual((300 - z["x"]) / z["s"], (300 - 10) / 0.5, places=6)
        self.assertAlmostEqual((200 - z["y"]) / z["s"], (200 - 20) / 0.5, places=6)
        self.assertEqual(r["pan"], {"x": 15, "y": 13, "s": 0.5})
        self.assertEqual(r["tweenMid"], {"view": {"x": 50, "y": 100, "s": 1.5}, "done": False})
        self.assertEqual(r["tweenEnd"], {"view": {"x": 100, "y": 200, "s": 2}, "done": True})
        self.assertEqual(r["tweenZero"]["done"], True)
        self.assertEqual(r["sse"], [{"kind": "data"}, {"kind": "elements"},
                                    {"kind": "design", "files": ["a.html", "sub/b.html"]},
                                    None, None, None])
        self.assertEqual(r["textTarget"], [False, True, False, True, False, True])
        self.assertEqual(r["keys"], ["Shift+1", "Shift+f", "f", "Escape"])
        km = r["keymap"]
        self.assertFalse(km["hTyping"])
        self.assertFalse(km["typingPrevented"])
        self.assertTrue(km["hTop"])
        self.assertTrue(km["topPrevented"])
        self.assertTrue(km["hBase"])
        self.assertFalse(km["hNone"])
        self.assertEqual(km["calls"], ["top", "base"])


if __name__ == "__main__":
    unittest.main()

"""
tests/test_inspect_cli.py — `drift inspect` and screenshot's `inspect:` line,
end to end through real `python -m drift.cli` subprocesses and headless Chromium.

One scratch project (never ~/.drift) is built once for the module: a desktop
screen type (1280x800) and a mobile one (375x667), a "dirty" design with one
of each problem, and a "clean" design. One `drift serve` runs for the module.
Chromium launches are the slow part, so each test makes one or two CLI calls
and asserts many facts from the result. Source of truth:
docs/notes/inspect-spec.md.
"""

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CMD_TIMEOUT = 90
SERVER_TIMEOUT = 15

# One of each problem. Selectors used by the tests: .fixed, .ell, .tiny, .faint.
#  - .fixed: 100 px box, nowrap text far wider, overflow visible  -> overflow
#  - .ell:   80 px box, overflow hidden + ellipsis                -> clipped
#  - .tiny:  30x30 button                                         -> tap-target (mobile only)
#  - .faint: #aaa on #fff                                         -> contrast
#  - inline script console.error                                  -> console
#  - <img src="nope.png">                                         -> request (404)
DIRTY_HTML = (
    "<!DOCTYPE html><html><head><style>"
    "body{margin:0;background:#fff;color:#000;font:16px/1.2 sans-serif}"
    ".fixed{width:100px;white-space:nowrap}"
    ".ell{width:80px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
    ".tiny{width:30px;height:30px;padding:0;display:block}"
    ".faint{color:#aaa}"
    "</style></head><body>"
    '<h1 data-drift="title">Title</h1>'
    '<div class="fixed" data-drift="fixed-box">This text is much wider than its fixed box</div>'
    '<div class="ell">An ellipsis clipped label that is far too long</div>'
    '<button class="tiny">x</button>'
    '<p class="faint">Low contrast copy</p>'
    '<img src="nope.png" width="10" height="10" alt="">'
    '<script>console.error("boom from page")</script>'
    "</body></html>"
)

CLEAN_HTML = (
    "<!DOCTYPE html><html><head><style>"
    "body{margin:0;background:#fff;color:#000;font:16px/1.2 sans-serif}"
    "</style></head><body><h1 data-drift=\"title\">Hello</h1><p>All fine here.</p></body></html>"
)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _png_size(path):
    head = Path(path).read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", head[16:24])


def _env():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def run_drift(project, *args):
    """Run the real CLI in `project`; return the CompletedProcess (caller checks the code)."""
    return subprocess.run(
        [sys.executable, "-m", "drift.cli", *args],
        cwd=project, capture_output=True, text=True, timeout=CMD_TIMEOUT, env=_env(),
    )


def drift_ok(project, *args):
    res = run_drift(project, *args)
    assert res.returncode == 0, f"drift {args} failed:\n{res.stdout}\n{res.stderr}"
    return res.stdout


def start_server(project):
    proc = subprocess.Popen(
        [sys.executable, "-m", "drift.cli", "serve", "--port", str(_free_port())],
        cwd=project, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_env(),
    )
    deadline = time.monotonic() + SERVER_TIMEOUT
    while time.monotonic() < deadline:
        assert proc.poll() is None, "server exited before it was running"
        res = run_drift(project, "--json", "serve", "--status")
        if res.stdout.strip() and json.loads(res.stdout).get("state") == "running":
            return proc
        time.sleep(0.2)
    proc.kill()
    raise AssertionError("server never reported state running")


def stop_server(project, proc):
    if proc.poll() is None:
        run_drift(project, "serve", "--stop")
        try:
            proc.wait(timeout=SERVER_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


def build_project(serve):
    """Scratch project: screens 1 desktop-dirty, 2 mobile-dirty, 3 mobile-clean. Returns (path, server|None)."""
    project = Path(tempfile.mkdtemp())
    server = None
    try:
        drift_ok(project, "init")
        drift_ok(project, "screen-type", "add", "mobile", "375x667")
        design = project / ".drift" / "design"
        (design / "dirty.html").write_text(DIRTY_HTML)
        (design / "clean.html").write_text(CLEAN_HTML)
        for name, file, stype in (
            ("DesktopDirty", "dirty.html", "desktop"),
            ("MobileDirty", "dirty.html", "mobile"),
            ("MobileClean", "clean.html", "mobile"),
        ):
            drift_ok(project, "screens", "add", "--name", name, "--file", file, "--screen-type", stype)
        if serve:
            server = start_server(project)
    except BaseException:
        teardown_project(project, server)
        raise
    return project, server


def teardown_project(project, server):
    if server is not None:
        stop_server(project, server)
    shutil.rmtree(project, ignore_errors=True)


_SHARED = {}  # one served project for every class that needs a server


def setUpModule():
    _SHARED["project"], _SHARED["server"] = build_project(serve=True)


def tearDownModule():
    teardown_project(_SHARED["project"], _SHARED["server"])


class ProjectCase(unittest.TestCase):
    """Uses the module's shared served project (read-only except screenshot PNGs)."""

    @classmethod
    def setUpClass(cls):
        cls.project = _SHARED["project"]

    def inspect_json(self, *args):
        res = run_drift(self.project, "--json", "inspect", *args)
        self.assertEqual(res.returncode, 0, f"inspect {args}:\n{res.stdout}\n{res.stderr}")
        return json.loads(res.stdout)

    def assert_error(self, *args, contains=None):
        # Error contract: exit 1, JSON mode prints {"error": "Error: ..."}.
        res = run_drift(self.project, "--json", "inspect", *args)
        self.assertEqual(res.returncode, 1, f"inspect {args} should fail:\n{res.stdout}\n{res.stderr}")
        data = json.loads(res.stdout)
        self.assertIn("error", data)
        if contains:
            self.assertIn(contains.lower(), data["error"].lower())
        return data


def by_check(issues):
    out = {}
    for i in issues:
        out.setdefault(i["check"], []).append(i)
    return out


class InspectMobile(ProjectCase):
    def test_data_shape_and_all_checks_on_mobile_variant(self):
        # Goal: one inspect on the 375x667 screen returns the full documented shape
        # and every seeded problem appears, including tap-target (mobile only).
        data = self.inspect_json("--type", "screen", "--id", "2")

        self.assertEqual(
            set(data),
            {"file", "variant_id", "width", "height", "elements_css", "rows", "issues", "unmatched", "truncated", "use"},
        )
        self.assertEqual(data["file"], "dirty.html")
        self.assertIsInstance(data["variant_id"], int)
        self.assertEqual((data["width"], data["height"]), (375, 667))
        self.assertIs(data["elements_css"], True)  # server running -> stylesheet injected
        self.assertIs(data["truncated"], False)
        self.assertEqual(data["unmatched"], [])

        # Rows: data-drift elements only (no --selector), in document order.
        self.assertEqual([r["key"] for r in data["rows"]], ["title", "fixed-box"])
        for row in data["rows"]:
            self.assertEqual(set(row), {"path", "key", "box", "styles"})
            self.assertEqual(set(row["box"]), {"x", "y", "w", "h"})
            self.assertGreater(row["box"]["w"], 0)
            for prop in ("display", "font-size", "font-weight", "line-height", "color",
                         "background-color", "padding", "margin", "gap", "border-radius"):
                self.assertIn(prop, row["styles"])

        # Issues: right shape, check names valid, report order = CHECKS order.
        order = ["page-scroll", "overflow", "clipped", "overlap", "tap-target", "contrast", "console", "request"]
        for issue in data["issues"]:
            self.assertEqual(set(issue), {"check", "path", "key", "message"})
            self.assertIn(issue["check"], order)
        positions = [order.index(i["check"]) for i in data["issues"]]
        self.assertEqual(positions, sorted(positions))

        found = by_check(data["issues"])
        for check in ("overflow", "clipped", "tap-target", "contrast", "console", "request"):
            self.assertIn(check, found, f"missing {check}: {data['issues']}")
        self.assertTrue(any(".fixed" in i["path"] for i in found["overflow"]))
        self.assertTrue(any(i["key"] == "fixed-box" for i in found["overflow"]))
        self.assertTrue(any(".ell" in i["path"] for i in found["clipped"]))
        self.assertTrue(any("button" in i["path"] for i in found["tap-target"]))
        self.assertTrue(any(".faint" in i["path"] for i in found["contrast"]))
        self.assertTrue(any("boom from page" in i["message"] for i in found["console"]))
        self.assertTrue(any("nope.png" in i["path"] for i in found["request"]))
        # Ignored noise: reload stream and favicon never reported.
        for i in found["request"]:
            self.assertNotIn("/sse/reload", i["path"])
            self.assertNotIn("favicon", i["path"])

    def test_variant_id_path_and_width_boundary(self):
        # Goal: --variant-id addresses the same variant, and --width overrides the
        # capture size. 601 is just past MOBILE_WIDTH_MAX, so tap-target must vanish.
        first = self.inspect_json("--type", "screen", "--id", "2")
        vid = first["variant_id"]

        at_600 = self.inspect_json("--variant-id", str(vid), "--width", "600")
        self.assertEqual(at_600["variant_id"], vid)
        self.assertEqual(at_600["file"], "dirty.html")
        self.assertEqual(at_600["width"], 600)
        self.assertEqual(at_600["height"], 667)  # screen type height kept
        self.assertIn("tap-target", by_check(at_600["issues"]))

        at_601 = self.inspect_json("--variant-id", str(vid), "--width", "601", "--height", "500")
        self.assertEqual((at_601["width"], at_601["height"]), (601, 500))
        self.assertNotIn("tap-target", by_check(at_601["issues"]))
        self.assertIn("overflow", by_check(at_601["issues"]))  # others unaffected

    def test_selector_prop_and_unmatched(self):
        # Goal: --selector adds rows, --prop adds a style key, and a selector that
        # matches nothing is listed in unmatched (not an error).
        data = self.inspect_json(
            "--type", "screen", "--id", "2",
            "--selector", ".ell", "--selector", ".no-such-thing", "--prop", "letter-spacing",
        )
        self.assertEqual(data["unmatched"], [".no-such-thing"])
        paths = [r["path"] for r in data["rows"]]
        self.assertTrue(any(".ell" in p for p in paths), paths)
        self.assertEqual([r["key"] for r in data["rows"]].count("title"), 1)  # data-drift rows kept
        for row in data["rows"]:
            self.assertIn("letter-spacing", row["styles"])
            self.assertIn("display", row["styles"])  # default props still present

    def test_class_and_js_apply_before_probe(self):
        # Goal: --class adds a class and --js runs before measurement; both change facts.
        data = self.inspect_json(
            "--type", "screen", "--id", "2",
            "--class", ".faint:dark", "--js", "document.title='x'; document.querySelector('.tiny').style.width='60px';",
            "--selector", ".tiny",
        )
        tiny = [r for r in data["rows"] if ".tiny" in r["path"]]
        self.assertEqual(len(tiny), 1)
        self.assertAlmostEqual(tiny[0]["box"]["w"], 60.0, delta=1.0)
        # Wider than before but still 30 tall -> still a tap-target miss.
        self.assertIn("tap-target", by_check(data["issues"]))


class InspectDesktop(ProjectCase):
    def test_desktop_has_no_tap_target_but_other_checks(self):
        # Goal: tap-target is mobile-only; at 1280 the 30x30 button is fine.
        data = self.inspect_json("--type", "screen", "--id", "1")
        self.assertEqual((data["width"], data["height"]), (1280, 800))
        found = by_check(data["issues"])
        self.assertNotIn("tap-target", found)
        for check in ("overflow", "clipped", "contrast", "console", "request"):
            self.assertIn(check, found)

    def test_text_output_renders_rows_issues_summary(self):
        # Goal: non-JSON render: exit 0 even with issues, issues grouped by check.
        res = run_drift(self.project, "inspect", "--type", "screen", "--id", "1")
        self.assertEqual(res.returncode, 0, res.stderr)
        for word in ("overflow", "clipped", "contrast", "console", "request", "fixed-box"):
            self.assertIn(word, res.stdout)


class InspectErrors(ProjectCase):
    # Error paths: every one must exit 1 with an error payload.
    def test_unknown_id(self):
        self.assert_error("--type", "screen", "--id", "999")

    def test_unknown_variant_id(self):
        self.assert_error("--variant-id", "999")

    def test_variant_id_with_type_rejected(self):
        self.assert_error("--variant-id", "1", "--type", "screen", contains="--variant-id")

    def test_no_target_rejected(self):
        self.assert_error()

    def test_type_without_id_rejected(self):
        self.assert_error("--type", "screen")

    def test_invalid_selector_names_it(self):
        self.assert_error("--type", "screen", "--id", "2", "--selector", "div[", contains="div[")

    def test_class_without_colon(self):
        self.assert_error("--type", "screen", "--id", "2", "--class", "nocolonhere")

    def test_inspect_writes_no_db_state(self):
        # Goal: inspect is read-only (no DB writes, no deltas): `tree` is identical before and after.
        before = drift_ok(self.project, "--json", "tree")
        self.inspect_json("--type", "screen", "--id", "3")
        self.assertEqual(drift_ok(self.project, "--json", "tree"), before)


class ScreenshotInspectLine(ProjectCase):
    def test_dirty_screenshot_has_inspect_line_after_lint_line(self):
        # Goal: screenshot still succeeds, writes the PNG at screen size, and prints
        # an `inspect:` summary line right after the `lint:` line with counts.
        res = run_drift(self.project, "screenshot", "--type", "screen", "--id", "2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        lines = res.stdout.splitlines()
        lint_at = next(i for i, l in enumerate(lines) if l.lstrip().startswith("lint:"))
        inspect_at = next(i for i, l in enumerate(lines) if l.lstrip().startswith("inspect:"))
        self.assertGreater(inspect_at, lint_at)
        line = lines[inspect_at]
        self.assertNotIn("inspect: clean", line)
        self.assertIn("issue", line)
        for check in ("overflow", "contrast"):
            self.assertIn(check, line)
        self.assertIn("drift inspect", line)  # points at the follow-up command
        vid = self.inspect_json("--type", "screen", "--id", "2")["variant_id"]
        png = self.project / ".drift" / "screenshots" / f"variant_{vid}.png"
        self.assertTrue(png.is_file())
        self.assertEqual(_png_size(png), (375, 667))

    def test_dirty_screenshot_json_has_inspect_counts(self):
        # Goal: data gains "inspect": {total, by_check}; counts agree with `drift inspect`.
        shot = json.loads(drift_ok(self.project, "--json", "screenshot", "--type", "screen", "--id", "2"))
        summary = shot["inspect"]
        self.assertEqual(set(summary), {"total", "by_check"})
        self.assertGreater(summary["total"], 0)
        self.assertEqual(sum(summary["by_check"].values()), summary["total"])
        for check in ("overflow", "clipped", "tap-target", "contrast", "console", "request"):
            self.assertGreaterEqual(summary["by_check"].get(check, 0), 1, check)
        for key in ("path", "lint", "elements_css", "width", "height"):
            self.assertIn(key, shot)  # existing contract kept

        full = self.inspect_json("--type", "screen", "--id", "2")
        expected = {k: len(v) for k, v in by_check(full["issues"]).items()}
        self.assertEqual(summary["by_check"], expected)

    def test_clean_page_reports_clean(self):
        # Goal: a page with no problems prints "inspect: clean" and zero counts.
        res = run_drift(self.project, "screenshot", "--type", "screen", "--id", "3")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertRegex(res.stdout, r"(?m)^\s*inspect: clean")
        shot = json.loads(drift_ok(self.project, "--json", "screenshot", "--type", "screen", "--id", "3"))
        self.assertEqual(shot["inspect"], {"total": 0, "by_check": {}})

    def test_element_crop_still_inspects_whole_page(self):
        # Goal: --element crops the PNG only; the inspect summary still covers the page.
        shot = json.loads(drift_ok(
            self.project, "--json", "screenshot", "--type", "screen", "--id", "2", "--element", ".fixed"))
        self.assertGreater(shot["inspect"]["total"], 0)


class NoServer(ProjectCase):
    @classmethod
    def setUpClass(cls):
        cls.project, cls._server = build_project(serve=False)

    @classmethod
    def tearDownClass(cls):
        teardown_project(cls.project, cls._server)

    def test_inspect_without_server_uses_file_url_and_warns(self):
        # Goal: server down -> file:// capture, elements_css False, same warning as screenshot.
        data = self.inspect_json("--type", "screen", "--id", "3")
        self.assertIs(data["elements_css"], False)
        self.assertEqual(data["file"], "clean.html")
        res = run_drift(self.project, "inspect", "--type", "screen", "--id", "3")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("warning:", res.stdout)
        self.assertIn("drift serve", res.stdout)


if __name__ == "__main__":
    unittest.main()

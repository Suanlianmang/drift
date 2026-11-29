"""
tests/test_cmd_screenshot_route.py — coverage for `drift screenshot --route`
(batch 2, item 4: drift/cli/cmd_top.py's _normalize_route/_route_slug/
_route_url and _cmd_screenshot_route).

Nothing here touches the real ~/.drift install or a real running server:
_running_server_info is patched directly (per CLAUDE.md's instruction that
~/.drift/server.json is global and must never be read/written by tests) —
it is the seam _cmd_screenshot_route actually reads (via
_server_project_status), not _running_server_port,
and find_chrome/run_chrome are patched so no Chrome process is ever spawned.
"""

import argparse
import subprocess
import unittest
from unittest.mock import patch

from drift import paths
from drift.cli import cmd_top
from drift.cli.cmd_top import _cmd_screenshot, _normalize_route, _route_slug, _route_url

from tests.testutil import DriftDBTestCase


def _server_info_for_this_project(port: int = 7842) -> dict:
    """A live-server snapshot whose "root" matches the current (scratch)
    project, so _server_project_status classifies it as "ok"."""
    return {"pid": 1, "port": port, "js_nonce": "n", "root": str(paths.DRIFT_DIR.parent.resolve())}


def _args(**overrides) -> argparse.Namespace:
    """Default screenshot Namespace matching build_top_parsers' `screenshot` parser."""
    base = dict(
        type=None, id=None, variant_id=None, width=1280, height=800,
        js=None, classes=[], element=None, route=None,
    )
    base.update(overrides)
    return argparse.Namespace(**base)


class NormalizeRouteTableTests(unittest.TestCase):
    """_normalize_route must turn whatever a user pastes into a canonical
    "#/..." hash fragment — table covers every input shape the docstring
    claims to accept, plus whitespace padding (common copy-paste noise)."""

    def test_bare_name(self):
        self.assertEqual(_normalize_route("elements"), "#/elements")

    def test_leading_slash_hash(self):
        self.assertEqual(_normalize_route("/#/elements"), "#/elements")

    def test_hash_without_slash(self):
        self.assertEqual(_normalize_route("#elements"), "#/elements")

    def test_already_canonical(self):
        self.assertEqual(_normalize_route("#/elements"), "#/elements")

    def test_query_string_preserved(self):
        # A route with its own query string (element detail page) must pass
        # through untouched aside from the hash normalization itself.
        self.assertEqual(
            _normalize_route("#/element?key=button/primary"),
            "#/element?key=button/primary",
        )

    def test_surrounding_whitespace_is_stripped(self):
        self.assertEqual(_normalize_route("  elements  "), "#/elements")

    def test_empty_string_raises(self):
        # assert route and route.strip() — an empty --route value is a
        # programmer/caller error, not a user-recoverable one.
        with self.assertRaises(AssertionError):
            _normalize_route("")

    def test_whitespace_only_raises(self):
        with self.assertRaises(AssertionError):
            _normalize_route("   ")


class RouteSlugTableTests(unittest.TestCase):
    """_route_slug must produce a filesystem-safe, deterministic slug:
    lowercase [a-z0-9-] only, runs collapsed, capped at 60 chars."""

    def test_bare_name(self):
        self.assertEqual(_route_slug("elements"), "elements")

    def test_query_string_characters_become_dashes(self):
        # Matches the exact example in the plan/docstring.
        self.assertEqual(
            _route_slug("#/element?key=button/primary"),
            "element-key-button-primary",
        )

    def test_uppercase_is_lowercased(self):
        self.assertEqual(_route_slug("Elements"), "elements")

    def test_runs_of_non_alnum_collapse_to_one_dash(self):
        self.assertEqual(_route_slug("a   b"), "a-b")

    def test_leading_and_trailing_dashes_are_stripped(self):
        # "/elements/" normalizes to "#/elements/" -> lstrip("#/") drops the
        # leading hash+slash, leaving a trailing "/" that becomes a dash,
        # which must then be stripped rather than left dangling.
        self.assertEqual(_route_slug("/elements/"), "elements")

    def test_capped_at_60_chars(self):
        long_route = "a" * 100
        slug = _route_slug(long_route)
        self.assertEqual(len(slug), 60)
        self.assertEqual(slug, "a" * 60)

    def test_route_that_normalizes_to_nothing_raises(self):
        # "#" alone normalizes to "#/" (see _normalize_route), whose slug
        # after lstrip("#/") is the empty string — the function's own
        # assertion must catch this rather than silently writing
        # "route-.png".
        with self.assertRaises(AssertionError):
            _route_slug("#")


class RouteUrlTableTests(unittest.TestCase):
    """_route_url builds the exact URL headless Chrome is pointed at."""

    def test_bare_route(self):
        self.assertEqual(
            _route_url(7842, "elements"),
            "http://localhost:7842/?capture=1#/elements",
        )

    def test_route_with_query_string(self):
        self.assertEqual(
            _route_url(1, "#/element?key=button/primary"),
            "http://localhost:1/?capture=1#/element?key=button/primary",
        )

    def test_zero_port_raises(self):
        with self.assertRaises(AssertionError):
            _route_url(0, "elements")

    def test_negative_port_raises(self):
        with self.assertRaises(AssertionError):
            _route_url(-1, "elements")


class ScreenshotRouteCombinationErrorTests(DriftDBTestCase):
    """--route can't be combined with any design-file-capture flag — each
    conflicting flag, tested individually, must produce the exact same
    fixed error text (the message doesn't enumerate which flags were
    actually passed, so one representative per flag is enough to prove
    each `if` branch in the conflict-detection list fires)."""

    EXPECTED = "Error: --route can't be combined with --type/--id/--variant-id/--element/--js/--class."

    def test_type_conflicts(self):
        result = _cmd_screenshot(_args(route="elements", type="screen"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], self.EXPECTED)
        self.assertEqual(result["data"]["error"], self.EXPECTED)

    def test_id_conflicts(self):
        result = _cmd_screenshot(_args(route="elements", id=5))
        self.assertEqual(result["text"], self.EXPECTED)

    def test_variant_id_conflicts(self):
        result = _cmd_screenshot(_args(route="elements", variant_id=3))
        self.assertEqual(result["text"], self.EXPECTED)

    def test_element_conflicts(self):
        result = _cmd_screenshot(_args(route="elements", element=".button"))
        self.assertEqual(result["text"], self.EXPECTED)

    def test_js_conflicts(self):
        result = _cmd_screenshot(_args(route="elements", js="document.title"))
        self.assertEqual(result["text"], self.EXPECTED)

    def test_class_conflicts(self):
        result = _cmd_screenshot(_args(route="elements", classes=[".x:y"]))
        self.assertEqual(result["text"], self.EXPECTED)

    def test_no_conflicting_flags_passes_through_to_server_check(self):
        # Negative control: with no conflicting flag set, the combination
        # check must NOT fire — proven by observing a *different* error
        # (server not running) rather than the combination error, since no
        # server is patched as running in this test.
        with patch.object(cmd_top, "_running_server_info", return_value=None):
            result = _cmd_screenshot(_args(route="elements"))
        self.assertNotEqual(result["text"], self.EXPECTED)


class ScreenshotRouteServerNotRunningTests(DriftDBTestCase):
    def test_server_not_running_is_an_error(self):
        with patch.object(cmd_top, "_running_server_info", return_value=None):
            result = _cmd_screenshot(_args(route="elements"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(
            result["text"],
            "Error: --route requires the drift server running (`drift serve`).",
        )

    def test_server_for_another_project_is_an_error_naming_both_projects(self):
        other = {"pid": 1, "port": 7842, "js_nonce": "n", "root": "/somewhere/else"}
        with patch.object(cmd_top, "_running_server_info", return_value=other), \
             patch.object(cmd_top, "run_chrome") as run_chrome:
            result = _cmd_screenshot(_args(route="elements"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("/somewhere/else", result["text"])
        self.assertIn(str(paths.DRIFT_DIR.parent.resolve()), result["text"])
        run_chrome.assert_not_called()

    def test_server_info_without_root_asks_for_a_restart(self):
        legacy = {"pid": 1, "port": 7842, "js_nonce": "n"}  # server.json predating project tracking
        with patch.object(cmd_top, "_running_server_info", return_value=legacy), \
             patch.object(cmd_top, "run_chrome") as run_chrome:
            result = _cmd_screenshot(_args(route="elements"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("drift serve --restart", result["text"])
        run_chrome.assert_not_called()


class _FakeChromeRecorder:
    """Records every run_chrome call and lets a test control the simulated
    result without ever spawning a real subprocess."""

    def __init__(self, returncode: int = 0, write_file: bool = True, stderr: str = ""):
        self.returncode = returncode
        self.write_file = write_file
        self.stderr = stderr
        self.calls: list[tuple] = []

    def __call__(self, url, out, width, height, extra=None, timeout=30):
        self.calls.append((url, out, width, height, extra))
        if self.write_file:
            out.write_bytes(b"fake-png-bytes")
        return subprocess.CompletedProcess([], returncode=self.returncode, stdout="", stderr=self.stderr)


class ScreenshotRouteCaptureTests(DriftDBTestCase):
    """End-to-end --route capture with server running (patched) and Chrome
    faked — covers the URL/args built for Chrome, the rc-124-is-ok-if-the-
    file-landed rule, the stale-PNG-unlink-before-capture guarantee, and the
    success JSON shape."""

    def setUp(self):
        super().setUp()
        self._server_patch = patch.object(cmd_top, "_running_server_info", return_value=_server_info_for_this_project())
        self._server_patch.start()
        self.addCleanup(self._server_patch.stop)
        self._find_chrome_patch = patch.object(cmd_top, "find_chrome", return_value="/usr/bin/fake-chrome")
        self._find_chrome_patch.start()
        self.addCleanup(self._find_chrome_patch.stop)

    def test_url_and_virtual_time_budget_passed_to_chrome(self):
        fake = _FakeChromeRecorder(returncode=0, write_file=True)
        with patch.object(cmd_top, "run_chrome", fake):
            result = _cmd_screenshot(_args(route="elements"))

        self.assertEqual(result["kind"], "lines")
        self.assertEqual(len(fake.calls), 1)
        url, out, width, height, extra = fake.calls[0]
        self.assertIn("/?capture=1#/elements", url)
        self.assertIn("--virtual-time-budget=5000", extra)

    def test_rc124_with_file_written_is_success_with_warning(self):
        # rc 124 (Chrome's own timeout) is tolerated iff the PNG actually
        # landed — an open long-lived connection (SSE) can keep Chrome alive
        # past the virtual-time budget's wall-clock analogue even after the
        # screenshot itself was taken.
        fake = _FakeChromeRecorder(returncode=124, write_file=True)
        with patch.object(cmd_top, "run_chrome", fake):
            result = _cmd_screenshot(_args(route="elements"))

        self.assertEqual(result["kind"], "lines")
        self.assertTrue(any("timed out" in line for line in result["lines"]))
        self.assertTrue(any(line.startswith("Screenshot saved:") for line in result["lines"]))

    def test_rc124_without_file_is_an_error(self):
        # Same timeout exit code, but no file landed -> must NOT be treated
        # as a tolerated-timeout success; this is a genuine failure.
        fake = _FakeChromeRecorder(returncode=124, write_file=False)
        with patch.object(cmd_top, "run_chrome", fake):
            result = _cmd_screenshot(_args(route="elements"))

        self.assertEqual(result["kind"], "error")
        self.assertIn("124", result["text"])

    def test_stale_route_png_is_unlinked_before_capture(self):
        # Pre-create a PNG at the exact path a previous (possibly failed)
        # `--route elements` run would have left behind. The fake Chrome in
        # this test deliberately does NOT write the file and asserts, at
        # call time, that the stale file is already gone — if production
        # code unlinked *after* calling run_chrome (or not at all), this
        # fake's internal assertion would fire and fail the test with a
        # clear message instead of silently passing.
        paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        stale = paths.SCREENSHOTS_DIR / "route-elements.png"
        stale.write_bytes(b"stale-leftover-from-a-failed-run")

        calls = []

        def fake_run_chrome(url, out, width, height, extra=None, timeout=30):
            calls.append(out)
            assert not out.exists(), "stale PNG must be unlinked before run_chrome is called"
            return subprocess.CompletedProcess([], returncode=1, stdout="", stderr="boom")

        with patch.object(cmd_top, "run_chrome", fake_run_chrome):
            result = _cmd_screenshot(_args(route="elements"))

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["kind"], "error")
        self.assertFalse(stale.exists())

    def test_success_json_shape(self):
        fake = _FakeChromeRecorder(returncode=0, write_file=True)
        with patch.object(cmd_top, "run_chrome", fake):
            result = _cmd_screenshot(_args(route="#/element?key=button/primary"))

        data = result["data"]
        self.assertEqual(set(data.keys()), {"path", "route", "url"})
        self.assertEqual(data["route"], "#/element?key=button/primary")
        self.assertIn("/?capture=1#/element?key=button/primary", data["url"])
        self.assertTrue(data["path"].endswith("route-element-key-button-primary.png"))

    def test_chrome_not_found_is_an_error(self):
        with patch.object(cmd_top, "find_chrome", return_value=None):
            result = _cmd_screenshot(_args(route="elements"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("Chrome/Chromium not found", result["text"])


if __name__ == "__main__":
    unittest.main()

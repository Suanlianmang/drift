"""
tests/test_cli_lint.py — CLI-level coverage for the var-fallback lint feature:

- drift/cli/cmd_quality.py: lint_file, lint_summary, lint_summary_line,
  and _cmd_lint's missing-file error path.
- drift/cli/cmd_top.py: _cmd_log and _cmd_screenshot gaining a "lint" key
  (screenshot also gains "elements_css") and a "lint:" output line.

Screenshot capture needs a real Chrome binary, which isn't available in a
test environment and must never be spawned by the test suite (CLAUDE.md:
capture/chrome.py's run_chrome is the only subprocess spawn in the
codebase). The screenshot tests below patch drift.cli.cmd_top.find_chrome,
drift.cli.cmd_top.run_chrome, and drift.cli.cmd_top._running_server_info so
no subprocess is ever spawned, and the out.exists() check is satisfied by
having the fake run_chrome actually create the (empty) output file.
"""

import argparse
import io
import json
import os
import unittest
from unittest.mock import patch

from drift import paths
from drift.cli import main
from drift.cli.cmd_quality import _cmd_lint, lint_file, lint_summary, lint_summary_line
from drift.cli.cmd_top import _cmd_log, _cmd_screenshot
from drift.db import entities as entities_db
from drift.db import variants as variants_db

from tests.testutil import DriftDBTestCase


def _write_design_file(name: str, content: str) -> None:
    (paths.DESIGN_DIR / name).write_text(content, encoding="utf-8")


# HTML with a known, stable lint fingerprint used across several tests:
# 2x no-raw-hex, 2x banned-phrase (tie on count with no-raw-hex, so
# lint_summary's by_check ordering — count desc, then name asc — is
# actually exercised: "banned-phrase" sorts before "no-raw-hex"), 1x
# var-fallback.
_MIXED_ISSUES_HTML = (
    '<div style="color:#111111">Lorem ipsum dolor</div>'
    '<div style="color:#222222">TODO fix this</div>'
    '<div style="border:var(--y, blue)"></div>'
)

_CLEAN_HTML = "<style>.card { color: var(--fg); }</style><p>Welcome.</p>"


class LintFileTests(DriftDBTestCase):
    """lint_file(name): reads from DESIGN_DIR, returns issues or None."""

    def test_reads_and_lints_an_existing_file(self):
        _write_design_file("a.html", _MIXED_ISSUES_HTML)
        issues = lint_file("a.html")
        self.assertIsNotNone(issues)
        checks_seen = {i.check for i in issues}
        self.assertEqual(checks_seen, {"no-raw-hex", "banned-phrase", "var-fallback"})

    def test_missing_file_returns_none_not_an_exception(self):
        self.assertIsNone(lint_file("does-not-exist.html"))

    def test_clean_file_returns_empty_list_not_none(self):
        # An empty issue list and "file couldn't be read" are different
        # outcomes — callers (lint_summary) must be able to tell them apart.
        _write_design_file("clean.html", _CLEAN_HTML)
        self.assertEqual(lint_file("clean.html"), [])


class LintSummaryTests(DriftDBTestCase):
    def test_missing_file_returns_none(self):
        self.assertIsNone(lint_summary("nope.html"))

    def test_summary_shape_for_a_file_with_issues(self):
        _write_design_file("a.html", _MIXED_ISSUES_HTML)
        summary = lint_summary("a.html")
        self.assertEqual(summary["file"], "a.html")
        self.assertEqual(summary["total"], 5)
        self.assertEqual(summary["by_check"], {"banned-phrase": 2, "no-raw-hex": 2, "var-fallback": 1})

    def test_by_check_ordered_by_count_desc_then_name_asc(self):
        # banned-phrase and no-raw-hex tie at count=2 — alphabetical order
        # ("banned-phrase" < "no-raw-hex") must break the tie, and the
        # count=1 var-fallback must sort last regardless of name.
        _write_design_file("a.html", _MIXED_ISSUES_HTML)
        summary = lint_summary("a.html")
        self.assertEqual(list(summary["by_check"].keys()), ["banned-phrase", "no-raw-hex", "var-fallback"])

    def test_clean_file_summary_has_zero_total_and_empty_by_check(self):
        _write_design_file("clean.html", _CLEAN_HTML)
        summary = lint_summary("clean.html")
        self.assertEqual(summary, {"file": "clean.html", "total": 0, "by_check": {}})


class LintSummaryLineTests(unittest.TestCase):
    """Exact-string assertions — this is user-facing CLI output, and the
    plan pins the precise wording, so a loose "contains" check would miss
    a wording regression."""

    def test_clean_summary_line(self):
        summary = {"file": "a.html", "total": 0, "by_check": {}}
        self.assertEqual(lint_summary_line(summary), "lint: clean (a.html)")

    def test_issues_summary_line(self):
        summary = {"file": "a.html", "total": 3, "by_check": {"var-fallback": 2, "banned-phrase": 1}}
        self.assertEqual(
            lint_summary_line(summary),
            "lint: 3 issue(s) in a.html — var-fallback ×2, banned-phrase ×1 → run `drift lint --file a.html`",
        )


class CmdLintTests(DriftDBTestCase):
    """_cmd_lint's own dispatch behavior, called directly (no argv parsing)."""

    def test_missing_file_via_dash_dash_file_is_an_error_not_a_zero_count(self):
        # Regression guard: before this feature, --file pointing at a
        # nonexistent file silently reported "0 issue(s)" instead of erroring.
        result = _cmd_lint(argparse.Namespace(file="missing.html"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("missing.html", result["data"]["error"])

    def test_existing_file_via_dash_dash_file_returns_its_issues(self):
        _write_design_file("a.html", _MIXED_ISSUES_HTML)
        result = _cmd_lint(argparse.Namespace(file="a.html"))
        self.assertEqual(result["kind"], "lines")
        # data is now {"issues": [...], "skipped": [...]}, not a bare list.
        self.assertEqual(len(result["data"]["issues"]), 5)
        self.assertTrue(all(issue["file"] == "a.html" for issue in result["data"]["issues"]))
        self.assertEqual(result["data"]["skipped"], [])

    def test_no_file_arg_lints_every_html_file_in_design_dir(self):
        _write_design_file("a.html", _MIXED_ISSUES_HTML)
        _write_design_file("b.html", _CLEAN_HTML)
        result = _cmd_lint(argparse.Namespace(file=None))
        self.assertEqual(result["kind"], "lines")
        files_seen = {issue["file"] for issue in result["data"]["issues"]}
        self.assertEqual(files_seen, {"a.html"})  # b.html is clean, contributes no issues
        self.assertEqual(result["data"]["skipped"], [])

    def test_no_design_dir_and_no_file_arg_returns_no_issues(self):
        # DriftDBTestCase's init_db() already created an empty DESIGN_DIR —
        # this exercises the "directory exists but has no .html files" branch.
        result = _cmd_lint(argparse.Namespace(file=None))
        self.assertEqual(result["kind"], "lines")
        self.assertEqual(result["data"], {"issues": [], "skipped": []})

    def test_dash_dash_file_pointing_at_a_directory_is_not_found_or_unreadable(self):
        # is_file() (not exists()) is the new gate — a directory named like an
        # HTML file must be rejected the same way a missing file is, not
        # crash on read_text() or silently report zero issues.
        (paths.DESIGN_DIR / "a-directory.html").mkdir()
        result = _cmd_lint(argparse.Namespace(file="a-directory.html"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("not found or unreadable", result["data"]["error"])
        self.assertIn("a-directory.html", result["data"]["error"])

    def test_dash_dash_file_pointing_at_non_utf8_file_is_not_found_or_unreadable(self):
        # File exists (passes is_file()) but can't be decoded as UTF-8 —
        # lint_file returns None for this, and _cmd_lint must still report
        # the same "not found or unreadable" error rather than crashing.
        (paths.DESIGN_DIR / "bad-encoding.html").write_bytes(b"\xff\xfe\x00\x01garbage")
        result = _cmd_lint(argparse.Namespace(file="bad-encoding.html"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("not found or unreadable", result["data"]["error"])
        self.assertIn("bad-encoding.html", result["data"]["error"])

    def test_whole_dir_mode_skips_unreadable_file_but_still_lints_the_rest(self):
        _write_design_file("good.html", _MIXED_ISSUES_HTML)
        (paths.DESIGN_DIR / "bad-encoding.html").write_bytes(b"\xff\xfe\x00\x01garbage")
        result = _cmd_lint(argparse.Namespace(file=None))
        self.assertEqual(result["kind"], "lines")
        self.assertEqual(result["data"]["skipped"], ["bad-encoding.html"])
        files_with_issues = {issue["file"] for issue in result["data"]["issues"]}
        self.assertEqual(files_with_issues, {"good.html"})
        self.assertIn("  skipped (unreadable): bad-encoding.html", result["lines"])


class CliMainLintTests(DriftDBTestCase):
    """End-to-end through drift.cli.main(argv, out): this exercises argv
    parsing, exit-code plumbing, and JSON rendering together, not just the
    command function in isolation. main() re-runs paths.configure(cwd()),
    so the process cwd must actually be the scratch project directory."""

    def setUp(self) -> None:
        super().setUp()
        self._original_cwd = os.getcwd()
        os.chdir(self.project_dir)
        self.addCleanup(os.chdir, self._original_cwd)

    def test_lint_missing_file_exits_non_zero(self):
        out = io.StringIO()
        code = main(["lint", "--file", "missing.html"], out)
        self.assertNotEqual(code, 0)
        self.assertIn("Error", out.getvalue())

    def test_lint_missing_file_json_mode_reports_error_data(self):
        out = io.StringIO()
        code = main(["--json", "lint", "--file", "missing.html"], out)
        self.assertNotEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertIn("error", payload)

    def test_lint_existing_clean_file_exits_zero(self):
        _write_design_file("clean.html", _CLEAN_HTML)
        out = io.StringIO()
        code = main(["lint", "--file", "clean.html"], out)
        self.assertEqual(code, 0)


class CmdLogLintKeyTests(DriftDBTestCase):
    """cmd_top._cmd_log must attach a "lint" key to its result data, derived
    from the target entity/variant's selected file, and print a "lint:" line
    only when a summary was actually produced."""

    def _make_screen_with_file(self, filename: str, content: str) -> dict:
        _write_design_file(filename, content)
        screen = entities_db.create_entity("screen", "Screen With File")
        entities_db.update_entity("screen", screen["id"], selected_file=filename)
        return entities_db.get_entity("screen", screen["id"])

    def test_log_result_has_lint_key_and_is_json_serializable(self):
        item = self._make_screen_with_file("a.html", _MIXED_ISSUES_HTML)
        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, outcome=None, message="tried a thing")
        result = _cmd_log(args)
        self.assertIn("lint", result["data"])
        self.assertIsNotNone(result["data"]["lint"])
        json.dumps(result["data"])  # must not raise — this is what --json prints verbatim

    def test_log_lines_include_a_lint_line_when_file_has_issues(self):
        item = self._make_screen_with_file("a.html", _MIXED_ISSUES_HTML)
        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, outcome=None, message="note")
        result = _cmd_log(args)
        lint_lines = [line for line in result["lines"] if line.startswith("lint:")]
        self.assertEqual(len(lint_lines), 1)
        self.assertIn("5 issue(s) in a.html", lint_lines[0])

    def test_log_uses_the_specified_variant_file_not_selected_file_when_variant_id_given(self):
        # An entity can have a selected_file that differs from the variant
        # being logged against — the lint must follow --variant-id's file.
        _write_design_file("selected.html", _CLEAN_HTML)
        _write_design_file("other-variant.html", _MIXED_ISSUES_HTML)
        screen = entities_db.create_entity("screen", "Multi Variant Screen")
        entities_db.update_entity("screen", screen["id"], selected_file="selected.html")
        variant = variants_db.create_variant("screen", screen["id"], "other-variant.html")
        item = entities_db.get_entity("screen", screen["id"])

        args = argparse.Namespace(type="screen", id=item["id"], variant_id=variant["id"], outcome=None, message="note")
        result = _cmd_log(args)
        self.assertEqual(result["data"]["lint"]["file"], "other-variant.html")
        self.assertEqual(result["data"]["lint"]["total"], 5)

    def test_log_lint_is_none_when_entity_has_no_selected_file(self):
        screen = entities_db.create_entity("screen", "No File Screen")
        item = entities_db.get_entity("screen", screen["id"])
        self.assertIsNone(item.get("selected_file"))

        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, outcome=None, message="note")
        result = _cmd_log(args)
        self.assertIsNone(result["data"]["lint"])
        lint_lines = [line for line in result["lines"] if line.startswith("lint:")]
        self.assertEqual(lint_lines, [])

    def test_log_reports_skipped_when_selected_file_is_missing_or_unreadable(self):
        # A resolvable file name that resolves to nothing readable in
        # DESIGN_DIR (never written) — distinct from "no selected file at
        # all": here there IS a target file, it's just unreadable, so the
        # lint step must say so explicitly rather than staying silent like
        # the "no file at all" case above.
        screen = entities_db.create_entity("screen", "Ghost File Screen")
        entities_db.update_entity("screen", screen["id"], selected_file="ghost.html")
        item = entities_db.get_entity("screen", screen["id"])

        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, outcome=None, message="note")
        result = _cmd_log(args)
        self.assertIsNone(result["data"]["lint"])
        self.assertIn("lint: skipped (file missing or unreadable: ghost.html)", result["lines"])


class CmdScreenshotLintKeyTests(DriftDBTestCase):
    """cmd_top._cmd_screenshot must attach "lint" and "elements_css" keys.

    Chrome is never actually spawned here: find_chrome/run_chrome/
    _running_server_info are all patched, and the fake run_chrome writes
    the expected output file itself so the post-capture out.exists() check
    (a real production behavior we are NOT weakening) still passes.
    """

    def _make_screen_with_file(self, filename: str, content: str) -> dict:
        _write_design_file(filename, content)
        screen = entities_db.create_entity("screen", "Screen With File")
        entities_db.update_entity("screen", screen["id"], selected_file=filename)
        return entities_db.get_entity("screen", screen["id"])

    def _fake_run_chrome(self, url, out, width, height, extra=None, timeout=30):
        import subprocess

        out.write_bytes(b"fake-png-bytes")
        return subprocess.CompletedProcess([], returncode=0, stdout="", stderr="")

    def test_screenshot_result_has_lint_and_elements_css_keys_no_server_running(self):
        item = self._make_screen_with_file("a.html", _MIXED_ISSUES_HTML)
        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, width=1280, height=800,
                                   js=None, classes=[], element=None)
        with patch("drift.cli.cmd_top.find_chrome", return_value="/fake/chrome"), \
             patch("drift.cli.cmd_top.run_chrome", side_effect=self._fake_run_chrome), \
             patch("drift.cli.cmd_top._running_server_info", return_value=None):
            result = _cmd_screenshot(args)

        self.assertEqual(result["kind"], "lines")
        self.assertIn("lint", result["data"])
        self.assertIsNotNone(result["data"]["lint"])
        self.assertEqual(result["data"]["elements_css"], False)  # no server running (port is None)
        json.dumps(result["data"])

    def test_screenshot_elements_css_true_when_server_is_running(self):
        item = self._make_screen_with_file("clean.html", _CLEAN_HTML)
        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, width=1280, height=800,
                                   js=None, classes=[], element=None)
        fake_server_info = {"pid": os.getpid(), "port": 7842, "js_nonce": "abc"}
        with patch("drift.cli.cmd_top.find_chrome", return_value="/fake/chrome"), \
             patch("drift.cli.cmd_top.run_chrome", side_effect=self._fake_run_chrome), \
             patch("drift.cli.cmd_top._running_server_info", return_value=fake_server_info):
            result = _cmd_screenshot(args)

        self.assertEqual(result["data"]["elements_css"], True)
        # clean.html has no lint issues, so lint_summary_line's "clean" text
        # should surface, and data["lint"]["total"] must be 0.
        self.assertEqual(result["data"]["lint"]["total"], 0)
        self.assertTrue(any(line.startswith("lint: clean") for line in result["lines"]))

    def test_screenshot_reports_skipped_when_selected_file_is_unreadable(self):
        # The design file must EXIST (design_file.exists() gates capture
        # before lint even runs) but fail to decode as UTF-8, so lint_summary
        # returns None for a reason distinct from "file not found".
        filename = "bad-encoding.html"
        (paths.DESIGN_DIR / filename).write_bytes(b"\xff\xfe\x00\x01garbage")
        screen = entities_db.create_entity("screen", "Unreadable File Screen")
        entities_db.update_entity("screen", screen["id"], selected_file=filename)
        item = entities_db.get_entity("screen", screen["id"])

        args = argparse.Namespace(type="screen", id=item["id"], variant_id=None, width=1280, height=800,
                                   js=None, classes=[], element=None)
        with patch("drift.cli.cmd_top.find_chrome", return_value="/fake/chrome"), \
             patch("drift.cli.cmd_top.run_chrome", side_effect=self._fake_run_chrome), \
             patch("drift.cli.cmd_top._running_server_info", return_value=None):
            result = _cmd_screenshot(args)

        self.assertIsNone(result["data"]["lint"])
        self.assertIn(f"lint: skipped (file missing or unreadable: {filename})", result["lines"])


if __name__ == "__main__":
    unittest.main()

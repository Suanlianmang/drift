"""
tests/test_cmd_elements_resolve.py — CLI-level coverage for commit f6b6ec7's
`drift elements resolve` command (drift/cli/cmd_elements.py) and
drift/cli/cmd_quality.py's params_by_key / lint footer tip additions.

These touch the real scratch DB (DriftDBTestCase) and real DESIGN_DIR files
under a fresh temp project dir — never the real ~/.drift install or the
todo-app-demo project, per CLAUDE.md.
"""

import argparse
import unittest

from drift import paths
from drift.cli.cmd_elements import dispatch_elements
from drift.cli.cmd_quality import _cmd_lint, params_by_key
from drift.db import elements as elements_db
from drift.db import prefs as prefs_db
from drift.db.prefs import GLOBAL_SCOPE_KEY

from tests.testutil import DriftDBTestCase


def _write_design_file(name: str, content: str) -> None:
    (paths.DESIGN_DIR / name).write_text(content, encoding="utf-8")


def _elem(role: str, variant: str, **params) -> dict:
    element = elements_db.get_or_create_element(role, variant, origin="manual")
    for name, value in params.items():
        elements_db.set_param(element["id"], name, value)
    return element


def _resolve_args(file: str, line=None, var=None, unresolved=False) -> argparse.Namespace:
    return argparse.Namespace(command="resolve", file=file, line=line, var=var, unresolved=unresolved)


class ParamsByKeyTests(DriftDBTestCase):
    """cmd_quality.params_by_key(keys) -> {key: {bare: (value, source)}} —
    mirrors generate_elements_css's merge order."""

    def test_live_element_param_beats_a_global_pref_of_the_same_name(self):
        _elem("button", "primary", radius="8px")
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "radius", "10px")
        result = params_by_key(["button/primary"])
        self.assertEqual(result["button/primary"]["radius"], ("8px", "param"))

    def test_role_pref_wins_over_global_pref_when_element_has_no_own_value(self):
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "radius", "10px")
        prefs_db.upsert_pref("role", "button", "radius", "6px")
        result = params_by_key(["button/ghost"])  # no elements row at all
        self.assertEqual(result["button/ghost"]["radius"], ("6px", "role-pref"))

    def test_global_pref_source_label_when_nothing_more_specific_exists(self):
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "shadow", "none")
        result = params_by_key(["anything/here"])
        self.assertEqual(result["anything/here"]["shadow"], ("none", "global-pref"))

    def test_key_outside_the_safe_charset_is_skipped_entirely(self):
        # elements_db._make_key rejects this role — run_scan would never
        # register it, so it must contribute nothing here either.
        result = params_by_key(["Bad Key!!/also bad"])
        self.assertEqual(result, {})

    def test_key_with_no_prefs_and_no_element_maps_to_an_empty_entry(self):
        result = params_by_key(["nothing/here"])
        self.assertEqual(result, {"nothing/here": {}})

    def test_multiple_keys_are_each_resolved_independently(self):
        _elem("surface", "card", bg="#fff")
        _elem("button", "primary", bg="#000")
        result = params_by_key(["surface/card", "button/primary"])
        self.assertEqual(set(result), {"surface/card", "button/primary"})
        self.assertEqual(result["surface/card"]["bg"], ("#fff", "param"))
        self.assertEqual(result["button/primary"]["bg"], ("#000", "param"))


class ElementsResolveBasicTests(DriftDBTestCase):
    """`drift elements resolve --file F`: per-use rows and summary counts."""

    def test_resolved_use_shows_key_value_and_source(self):
        _elem("button", "primary", bg="#1c1917")
        _write_design_file("t.html", '<button data-drift="button/primary" class="btn"></button><style>.btn{background:var(--bg)}</style>')
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertEqual(result["data"]["summary"], {"total": 1, "resolved": 1, "unresolved": 0, "partial": 0, "unknown": 0})
        self.assertIn("button/primary = #1c1917 (param @ button/primary)", result["lines"][1])

    def test_inherited_resolution_is_marked_in_the_json_and_the_line(self):
        _elem("surface", "page", muted="#78716c")
        _elem("button", "primary", bg="#1c1917")
        _write_design_file(
            "t.html",
            '<body data-drift="surface/page"><button data-drift="button/primary" class="btn"></button></body>'
            "<style>.btn{color:var(--muted)}</style>",
        )
        result = dispatch_elements(_resolve_args("t.html"))
        use_json = result["data"]["uses"][0]
        self.assertTrue(use_json["targets"][0]["resolved"]["inherited"])
        self.assertIn("inherited", result["lines"][1])

    def test_multiple_elements_matched_by_one_selector_collapse_with_a_count_suffix(self):
        _elem("button", "nav", **{"nav-border": "#000"})
        _write_design_file(
            "t.html",
            '<button data-drift="button/nav" class="nav-btn"></button>'
            '<button data-drift="button/nav" class="nav-btn"></button>'
            "<style>.nav-btn{border-color:var(--nav-border)}</style>",
        )
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertIn("button/nav ×2", result["lines"][1])

    def test_untagged_element_reports_unresolved_with_tag_hint(self):
        _write_design_file("t.html", '<div class="other"></div><style>.other{color:var(--missing)}</style>')
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertEqual(result["data"]["summary"]["unresolved"], 1)
        self.assertIn("UNRESOLVED", result["lines"][1])
        self.assertIn("tag div.other or an ancestor", result["lines"][1])

    def test_no_match_lists_file_keys_in_the_rhs(self):
        _elem("role", "variant")
        _write_design_file(
            "t.html",
            '<div data-drift="role/variant"></div><div class="x"></div><style>.y{color:var(--fg)}</style>',
        )
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertIn("no markup match", result["lines"][1])
        self.assertIn("role/variant", result["lines"][1])

    def test_no_data_drift_element_at_all_says_so_in_the_no_match_rhs(self):
        _write_design_file("t.html", '<div class="x"></div><style>.y{color:var(--fg)}</style>')
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertIn("this file has no data-drift element", result["lines"][1])

    def test_multi_target_use_lists_each_target_on_its_own_sub_line(self):
        _elem("a", "b", fg="red")
        _elem("c", "d", fg="green")
        _write_design_file(
            "t.html",
            '<div data-drift="a/b" class="x"></div><div data-drift="c/d" class="x"></div>'
            "<style>.x{color:var(--fg)}</style>",
        )
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertIn("2 targets", result["lines"][1])
        self.assertEqual(len(result["lines"]), 1 + 1 + 2)  # header + summary line + 2 target sub-lines

    def test_empty_file_with_no_var_uses_reports_none(self):
        _write_design_file("empty.html", "<div>plain</div>")
        result = dispatch_elements(_resolve_args("empty.html"))
        self.assertEqual(result["data"]["summary"]["total"], 0)
        self.assertIn("  (none)", result["lines"])


class ElementsResolveFilterTests(DriftDBTestCase):
    """--line / --var filters, with and without the "--" prefix, and
    --unresolved."""

    def setUp(self):
        super().setUp()
        _elem("button", "primary", bg="#000")
        _write_design_file(
            "t.html",
            '<button data-drift="button/primary" class="btn"></button>\n'
            '<div class="other"></div>\n'
            "<style>\n.btn{background:var(--bg)}\n.other{color:var(--missing)}\n</style>",
        )

    def test_filter_by_line_only_returns_uses_on_that_line(self):
        result = dispatch_elements(_resolve_args("t.html", line=4))
        self.assertEqual(result["data"]["summary"]["total"], 1)
        self.assertEqual(result["data"]["uses"][0]["line"], 4)

    def test_filter_by_line_with_no_matching_uses_is_empty(self):
        result = dispatch_elements(_resolve_args("t.html", line=999))
        self.assertEqual(result["data"]["summary"]["total"], 0)

    def test_filter_by_var_without_leading_dashes(self):
        result = dispatch_elements(_resolve_args("t.html", var="bg"))
        self.assertEqual(result["data"]["summary"]["total"], 1)
        self.assertEqual(result["data"]["uses"][0]["var"], "--bg")

    def test_filter_by_var_with_leading_dashes(self):
        result = dispatch_elements(_resolve_args("t.html", var="--bg"))
        self.assertEqual(result["data"]["summary"]["total"], 1)

    def test_unresolved_flag_excludes_resolved_uses(self):
        result = dispatch_elements(_resolve_args("t.html", unresolved=True))
        self.assertEqual(result["data"]["summary"]["total"], 1)
        self.assertEqual(result["data"]["uses"][0]["var"], "--missing")

    def test_combined_line_and_var_filters(self):
        result = dispatch_elements(_resolve_args("t.html", line=5, var="missing"))
        self.assertEqual(result["data"]["summary"]["total"], 1)
        self.assertEqual(result["data"]["uses"][0]["line"], 5)

        result_mismatched = dispatch_elements(_resolve_args("t.html", line=4, var="missing"))
        self.assertEqual(result_mismatched["data"]["summary"]["total"], 0)


class ElementsResolveErrorTests(DriftDBTestCase):
    def test_file_not_found_returns_the_same_error_text_lint_uses(self):
        result = dispatch_elements(_resolve_args("does-not-exist.html"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["data"]["error"], "Error: not found or unreadable in .drift/design/: does-not-exist.html")


class ElementsResolveJsonShapeTests(DriftDBTestCase):
    """data["uses"][i] carries every documented field, and candidates are
    only populated for no-match/unsupported/all-unknown-governance uses."""

    def test_use_json_has_every_documented_key(self):
        _elem("button", "primary", bg="#000")
        _write_design_file("t.html", '<button data-drift="button/primary" class="btn"></button><style>.btn{background:var(--bg, red)}</style>')
        result = dispatch_elements(_resolve_args("t.html"))
        use_json = result["data"]["uses"][0]
        expected_keys = {"line", "var", "fallback", "context", "selector", "match", "status", "defined_on", "targets", "candidates"}
        self.assertEqual(set(use_json), expected_keys)
        self.assertEqual(use_json["fallback"], "red")

    def test_candidates_populated_for_a_no_match_use(self):
        _elem("role", "variant")
        _write_design_file("t.html", '<div data-drift="role/variant"></div><div class="x"></div><style>.y{color:var(--fg)}</style>')
        result = dispatch_elements(_resolve_args("t.html"))
        use_json = result["data"]["uses"][0]
        self.assertEqual(use_json["candidates"], ["role/variant"])

    def test_candidates_empty_for_a_resolved_use(self):
        _elem("button", "primary", bg="#000")
        _write_design_file("t.html", '<button data-drift="button/primary" class="btn"></button><style>.btn{background:var(--bg)}</style>')
        result = dispatch_elements(_resolve_args("t.html"))
        self.assertEqual(result["data"]["uses"][0]["candidates"], [])


class LintFooterTipTests(DriftDBTestCase):
    """_cmd_lint's human-output footer tip appears only when a var-fallback
    or unregistered-param issue actually fired, and never changes the JSON
    payload shape."""

    def test_tip_appears_when_unregistered_param_fires(self):
        _write_design_file("t.html", '<div data-drift="a/b"></div><style>.x{color:var(--fg)}</style>')
        result = _cmd_lint(argparse.Namespace(file="t.html"))
        self.assertTrue(any("tip:" in line for line in result["lines"]))
        self.assertIn("drift elements resolve --file <f> --unresolved", " ".join(result["lines"]))

    def test_tip_absent_when_the_file_is_lint_clean(self):
        _elem("clean", "one", fg="#111111")
        _write_design_file("clean.html", '<div data-drift="clean/one"></div><style>.clean{color:var(--fg)}</style>')
        result = _cmd_lint(argparse.Namespace(file="clean.html"))
        self.assertFalse(any("tip:" in line for line in result["lines"]))

    def test_tip_absent_when_only_unrelated_checks_fire(self):
        # no-raw-hex fires, var-fallback/unregistered-param do not.
        _write_design_file("t.html", '<div style="color:#ff0000"></div>')
        result = _cmd_lint(argparse.Namespace(file="t.html"))
        self.assertTrue(any(i["check"] == "no-raw-hex" for i in result["data"]["issues"]))
        self.assertFalse(any("tip:" in line for line in result["lines"]))

    def test_tip_never_affects_the_json_data_payload(self):
        _write_design_file("t.html", '<div data-drift="a/b"></div><style>.x{color:var(--fg)}</style>')
        result = _cmd_lint(argparse.Namespace(file="t.html"))
        self.assertEqual(set(result["data"]), {"issues", "skipped"})


if __name__ == "__main__":
    unittest.main()

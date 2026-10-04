"""
tests/test_demo_fixtures.py — demo-level assertions for commit f6b6ec7, using
real-world design files copied verbatim into tests/fixtures/todo/ (from the
todo-app-demo project's .drift/design/*.html — never read from /Users/...
at test time; the fixtures are self-contained files under the repo).

The DB state seeded in setUp mirrors the real demo DB's elements/params/prefs
exactly (verified read-only against
/Users/lethil/Desktop/todo-app-demo/.drift/design.db — see CLAUDE.md's rule
against running install.sh or touching that project otherwise; reading its
sqlite file for ground truth is fine).

Every count/line/key asserted below was checked by actually running
var_scope.analyze / cmd_quality.params_by_key / use_status against these
exact fixtures first — not hand-derived — including the surprising ones the
plan calls out explicitly (23 not 22 var() uses in todo-focus.html; L23's
single-entry chain is NOT "inherited").
"""

import unittest
from pathlib import Path

from drift import paths
from drift.analysis import var_scope
from drift.cli import cmd_quality
from drift.db import elements as elements_db
from drift.db import prefs as prefs_db
from drift.db.prefs import GLOBAL_SCOPE_KEY

from tests.testutil import DriftDBTestCase

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "todo"


def _elem(role: str, variant: str, **params) -> dict:
    element = elements_db.get_or_create_element(role, variant, origin="manual")
    for name, value in params.items():
        elements_db.set_param(element["id"], name, value)
    return element


def _seed_demo_db() -> None:
    """Mirrors the todo-app-demo DB's elements/params/prefs exactly (see
    module docstring)."""
    _elem("surface", "page", bg="#f5f5f4", muted="#78716c", text="#1c1917")
    _elem("surface", "card", bg="#ffffff", border="#e7e5e4", radius="10px", shadow="none")
    _elem("button", "primary", bg="#1c1917", fg="#ffffff", radius="8px", shadow="none")
    _elem("button", "nav", **{"nav-bg": "#ffffff", "nav-border": "#e7e5e4"})
    _elem("input", "default", bg="#f5f5f4", border="#e7e5e4", radius="8px")
    _elem("control", "check", bg="#1c1917")
    _elem("badge", "count", **{"count-bg": "#f5f5f4"})
    _elem("task", "row", **{"task-bg": "#f5f5f4"})
    _elem("modal", "default", **{
        "modal-accent": "#1c1917", "modal-bg": "#ffffff", "modal-border": "#e7e5e4", "modal-radius": "14px",
    })
    prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "border", "#e7e5e4")
    prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "radius", "10px")
    prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "shadow", "none")


def _read_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def _analyze_with_seeded_db(name: str):
    """analyze() the fixture, then resolve it against the seeded DB's
    params_by_key — the same two-step cmd_elements._cmd_resolve performs."""
    text = _read_fixture(name)
    report = var_scope.analyze(text)
    params = cmd_quality.params_by_key(report.keys)
    return text, report, params


class TodoFocusDemoTests(DriftDBTestCase):
    """todo-focus.html: 23 var() uses (NOT 22 — the extra one is the
    SECOND var(--muted) on L40, easy to miss by eye), all 23 resolve."""

    def setUp(self):
        super().setUp()
        _seed_demo_db()
        self.text, self.report, self.params = _analyze_with_seeded_db("todo-focus.html")

    def test_exactly_23_var_uses(self):
        self.assertEqual(len(self.report.uses), 23)

    def test_every_use_resolves(self):
        statuses = [var_scope.use_status(u, self.params) for u in self.report.uses]
        self.assertTrue(all(s == "resolved" for s in statuses), statuses)

    def test_nav_btn_selector_collapses_two_elements_with_a_count_of_2(self):
        use = next(u for u in self.report.uses if u.line == 38)
        self.assertEqual(use.selector, ".nav-btn")
        self.assertEqual(len(use.targets), 1)
        self.assertEqual(use.targets[0].count, 2)
        self.assertEqual(use.targets[0].chain[0], "button/nav")

    def test_l83_border_resolves_at_button_primary_itself_via_global_pref(self):
        # `.card.done .complete-btn`'s border resolves at button/primary
        # itself (global-pref merged there), NOT at its surface/card
        # ancestor — this is the plan's headline "fix suggestion" example.
        use = next(u for u in self.report.uses if u.line == 83 and u.name == "--border")
        self.assertEqual(use.selector, ".card.done .complete-btn")
        target = use.targets[0]
        resolution = var_scope.resolve(target, "border", self.params)
        self.assertEqual(resolution.key, "button/primary")
        self.assertEqual(resolution.value, "#e7e5e4")
        self.assertEqual(resolution.source, "global-pref")
        self.assertFalse(resolution.inherited)

    def test_l84_muted_is_inherited_from_surface_page(self):
        use = next(u for u in self.report.uses if u.line == 84 and u.name == "--muted")
        target = use.targets[0]
        resolution = var_scope.resolve(target, "muted", self.params)
        self.assertEqual(resolution.key, "surface/page")
        self.assertTrue(resolution.inherited)

    def test_l23_muted_resolves_at_surface_page_but_is_not_inherited(self):
        # .progress's own chain is the SINGLE-entry (surface/page,) — the
        # plan explicitly flags this as NOT "inherited" even though L84's
        # otherwise-identical resolution (surface/page, muted) IS: inherited
        # is about chain POSITION (key != chain[0]), not about the source.
        use = next(u for u in self.report.uses if u.line == 23 and u.name == "--muted")
        target = use.targets[0]
        self.assertEqual(target.chain, ("surface/page",))
        resolution = var_scope.resolve(target, "muted", self.params)
        self.assertEqual(resolution.key, "surface/page")
        self.assertFalse(resolution.inherited)

    def test_l94_footer_button_collapses_two_buttons_resolved_at_surface_page(self):
        use = next(u for u in self.report.uses if u.line == 94)
        self.assertEqual(use.selector, ".footer button")
        self.assertEqual(use.targets[0].count, 2)
        resolution = var_scope.resolve(use.targets[0], "muted", self.params)
        self.assertEqual(resolution.key, "surface/page")

    def test_l110_and_l111_add_box_resolve_at_modal_default(self):
        for line in (110, 111):
            use = next(u for u in self.report.uses if u.line == line)
            self.assertEqual(use.selector, ".add-box")
            self.assertEqual(use.targets[0].chain[0], "modal/default")

    def test_l125_add_box_input_focus_muted_is_inherited_from_surface_page(self):
        use = next(u for u in self.report.uses if u.line == 125)
        self.assertEqual(use.selector, ".add-box input:focus")
        resolution = var_scope.resolve(use.targets[0], "muted", self.params)
        self.assertEqual(resolution.key, "surface/page")
        self.assertTrue(resolution.inherited)


class TodoFlatDemoTests(DriftDBTestCase):
    """todo-flat.html: 22 uses total, 17 resolved / 5 unknown."""

    def setUp(self):
        super().setUp()
        _seed_demo_db()
        self.text, self.report, self.params = _analyze_with_seeded_db("todo-flat.html")

    def test_counts_22_total_17_resolved_5_unknown(self):
        self.assertEqual(len(self.report.uses), 22)
        statuses = [var_scope.use_status(u, self.params) for u in self.report.uses]
        self.assertEqual(statuses.count("resolved"), 17)
        self.assertEqual(statuses.count("unknown"), 5)
        self.assertEqual(statuses.count("partial"), 0)
        self.assertEqual(statuses.count("unresolved"), 0)

    def test_the_five_unknown_uses_are_exactly_these_lines(self):
        unknown_lines = sorted(
            u.line for u in self.report.uses if var_scope.use_status(u, self.params) == "unknown"
        )
        self.assertEqual(unknown_lines, [75, 83, 102, 109, 126])

    def test_l75_li_selector_is_a_no_match_with_candidates(self):
        use = next(u for u in self.report.uses if u.line == 75)
        self.assertEqual(use.selector, "li")
        self.assertEqual(use.match, "no-match")

    def test_add_row_button_resolves_to_button_primary_after_dropping_the_ready_class(self):
        # ".add-row button.ready" — "ready" is JS-toggled (never present in
        # static/script markup), so it's dropped and the compound still
        # matches the real <button data-drift="button/primary"> element.
        matching_uses = [u for u in self.report.uses if u.selector and "add-row button" in u.selector]
        self.assertTrue(matching_uses, "expected at least one var() use on .add-row button*")
        for use in matching_uses:
            if use.match != "no-match":
                self.assertTrue(
                    any(t.chain and t.chain[0] == "button/primary" for t in use.targets),
                    f"use at L{use.line} did not resolve under button/primary: {use.targets!r}",
                )

    def test_li_done_check_matches_via_the_approximate_path(self):
        matching = [u for u in self.report.uses if u.selector == "li.done .check"]
        self.assertTrue(matching)
        for use in matching:
            self.assertEqual(use.match, "approximate")
            self.assertTrue(any(t.chain and t.chain[0] == "control/check" for t in use.targets))


class TodoColumnsDemoTests(DriftDBTestCase):
    """todo-columns.html: 19 uses total, 9 resolved / 10 unknown."""

    def setUp(self):
        super().setUp()
        _seed_demo_db()
        self.text, self.report, self.params = _analyze_with_seeded_db("todo-columns.html")

    def test_counts_19_total_9_resolved_10_unknown(self):
        self.assertEqual(len(self.report.uses), 19)
        statuses = [var_scope.use_status(u, self.params) for u in self.report.uses]
        self.assertEqual(statuses.count("resolved"), 9)
        self.assertEqual(statuses.count("unknown"), 10)

    def test_column_selector_lines_23_to_26_are_all_no_match_with_candidates(self):
        # .column is set via JS property assignment (col.className =
        # 'column'), never as a literal class= attribute anywhere in the
        # script-tokenized markup — so it can never appear in known_classes.
        for line in (23, 24, 25, 26):
            use = next(u for u in self.report.uses if u.line == line)
            self.assertEqual(use.selector, ".column")
            self.assertEqual(use.match, "no-match")
            self.assertTrue(use.targets == ())

    def test_task_selector_line_79_is_no_match(self):
        use = next(u for u in self.report.uses if u.line == 79)
        self.assertEqual(use.selector, ".task")
        self.assertEqual(use.match, "no-match")

    def test_the_ten_unknown_lines_match_exactly(self):
        unknown_lines = sorted(
            u.line for u in self.report.uses if var_scope.use_status(u, self.params) == "unknown"
        )
        self.assertEqual(unknown_lines, [23, 24, 25, 26, 44, 63, 79, 90, 95, 102])


class DemoRelatedBugAndMessageTests(DriftDBTestCase):
    """Two more plan-called-out scenarios that don't belong to a specific
    fixture file: removing button/nav's nav-border changes the lint hint
    to name the real key, and a minimal tag-first case."""

    def test_removing_nav_border_changes_l38s_lint_hint_to_name_button_nav(self):
        from drift.analysis.lint import check_unregistered_param

        # Seed WITHOUT nav-border (simulating "removed") — bg stays so the
        # element identity still exists.
        _elem("button", "nav", **{"nav-bg": "#ffffff"})
        text = _read_fixture("todo-focus.html")
        issues = check_unregistered_param(text, "todo-focus.html", set())
        nav_border_issue = next(i for i in issues if "nav-border" in i.message)
        self.assertIn("Set it on button/nav (governs `.nav-btn`):", nav_border_issue.message)
        self.assertIn("drift elements set --key button/nav --param nav-border --value", nav_border_issue.message)

    def test_minimal_tag_first_case_names_the_div_x_element(self):
        from drift.analysis.lint import check_unregistered_param

        text = '<div class="x"></div><style>.x{color:var(--fg)}</style>'
        issues = check_unregistered_param(text, "f.html", set())
        self.assertEqual(len(issues), 1)
        self.assertIn("`.x` (div.x) has no data-drift ancestor", issues[0].message)


if __name__ == "__main__":
    unittest.main()

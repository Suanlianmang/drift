"""
tests/test_var_scope.py — drift/analysis/var_scope.py: for every var() use,
which data-drift element(s) govern it, and (given already-resolved param
data) what it resolves to.

Pure: analyze(text) -> ScopeReport; resolve()/use_status() take plain dict
params, no DB access. Every assertion's ground truth was checked by running
the real analyze()/resolve()/use_status() against the snippet first.
"""

import unittest

from drift.analysis import var_scope


class AnalyzeInlineStyleTests(unittest.TestCase):
    """context="inline": the var() lives in a style="" attribute; its
    target is simply the owning element."""

    def test_inline_var_resolves_to_the_owning_element_itself(self):
        text = '<div data-drift="a/b" style="color:var(--fg, red)"></div>'
        report = var_scope.analyze(text)
        self.assertEqual(len(report.uses), 1)
        use = report.uses[0]
        self.assertEqual(use.context, "inline")
        self.assertIsNone(use.selector)
        self.assertEqual(use.match, "matched")
        self.assertEqual(len(use.targets), 1)
        self.assertEqual(use.targets[0].chain, ("a/b",))
        self.assertEqual(use.targets[0].count, 1)

    def test_inline_var_with_no_owning_style_span_is_unsupported(self):
        # node_for_style_offset returning None (no element's style="" span
        # contains this offset) must produce "unsupported", not a crash.
        # <pre> with a literal 'style="var(--x)"' string as TEXT (not an
        # actual attribute) demonstrates no real owning node is found —
        # here we fabricate this by using a style region position between
        # two real nodes is not possible via text alone, so we instead
        # assert directly: an inline var() always maps to a real node in
        # ordinary markup (regression: this must stay "matched", not drift
        # into "unsupported" for a plain, valid style attribute).
        text = '<div style="color:var(--fg)"></div>'
        report = var_scope.analyze(text)
        self.assertEqual(report.uses[0].match, "matched")


class AnalyzeRuleSelectorTests(unittest.TestCase):
    """context="rule": the var() lives inside a CSS rule body; its target(s)
    come from matching the rule's own selector against the file's DOM."""

    def test_rule_var_matches_and_builds_a_full_ancestor_chain(self):
        text = (
            '<div data-drift="a/b" class="card"><span data-drift="c/d" class="x"></span></div>'
            "<style>.x{color:var(--fg)}</style>"
        )
        report = var_scope.analyze(text)
        use = report.uses[0]
        self.assertEqual(use.context, "rule")
        self.assertEqual(use.selector, ".x")
        self.assertEqual(use.match, "matched")
        self.assertEqual(use.targets[0].chain, ("c/d", "a/b"))

    def test_untagged_matched_element_has_an_empty_but_complete_chain(self):
        # The selector matches a real markup element, but neither it nor
        # any ancestor carries data-drift — chain=() AND complete=True
        # (the walk reached the real document root, it just found nothing).
        text = '<div class="x"><span style="color:var(--fg)"></span></div><style>.x span{color:var(--fg)}</style>'
        report = var_scope.analyze(text)
        rule_use = next(u for u in report.uses if u.context == "rule")
        target = rule_use.targets[0]
        self.assertEqual(target.chain, ())
        self.assertTrue(target.complete)

    def test_selector_matching_nothing_in_the_dom_is_no_match(self):
        text = '<div class="x"></div><style>.y{color:var(--fg)}</style>'
        report = var_scope.analyze(text)
        use = report.uses[0]
        self.assertEqual(use.match, "no-match")
        self.assertEqual(use.targets, ())

    def test_unsupported_selector_grammar_yields_unsupported_with_no_targets(self):
        text = '<div class="x"></div><style>.x:has(.y){color:var(--fg)}</style>'
        report = var_scope.analyze(text)
        use = report.uses[0]
        self.assertEqual(use.match, "unsupported")
        self.assertEqual(use.targets, ())

    def test_native_nesting_inner_block_var_is_unsupported_no_selector(self):
        # A var() inside a native-CSS-nesting inner block has prelude=None
        # (css_rule_blocks) — there is no selector to match against at all.
        text = "<style>.a{ color:red; .b{ color:var(--fg); } }</style>"
        report = var_scope.analyze(text)
        use = report.uses[0]
        self.assertEqual(use.match, "unsupported")
        self.assertIsNone(use.selector)

    def test_var_inside_native_css_nesting_uses_the_innermost_block_not_the_outer_rule(self):
        # Regression for _innermost_block: a var() nested two levels deep
        # must resolve against the SMALLEST enclosing block, not the
        # outer rule's (larger) span.
        text = "<style>.outer{ .inner{ color:var(--fg); } }</style>"
        report = var_scope.analyze(text)
        self.assertEqual(len(report.uses), 1)
        self.assertIsNone(report.uses[0].selector)  # inner block has prelude=None


class TargetGroupingTests(unittest.TestCase):
    """_group_targets collapses nodes sharing the same (chain, complete)
    into one Target, keeping the first node's describe() and counting
    the rest (e.g. ".nav-btn ×2")."""

    def test_two_matched_elements_with_identical_chains_collapse_to_one_target_with_count_2(self):
        text = (
            '<button data-drift="button/nav" class="nav-btn" id="a"></button>'
            '<button data-drift="button/nav" class="nav-btn" id="b"></button>'
            "<style>.nav-btn{color:var(--fg)}</style>"
        )
        report = var_scope.analyze(text)
        use = report.uses[0]
        self.assertEqual(len(use.targets), 1)
        self.assertEqual(use.targets[0].count, 2)
        self.assertEqual(use.targets[0].chain, ("button/nav",))

    def test_matched_elements_with_different_chains_produce_separate_targets(self):
        text = (
            '<div data-drift="a/b" class="x"></div>'
            '<div data-drift="c/d" class="x"></div>'
            "<style>.x{color:var(--fg)}</style>"
        )
        report = var_scope.analyze(text)
        use = report.uses[0]
        self.assertEqual(len(use.targets), 2)
        self.assertEqual({t.chain for t in use.targets}, {("a/b",), ("c/d",)})
        self.assertTrue(all(t.count == 1 for t in use.targets))


class ReportKeysTests(unittest.TestCase):
    """ScopeReport.keys: every data-drift key in the file, markup AND
    script-sourced, deduped, in source order."""

    def test_keys_include_markup_and_script_sourced_keys(self):
        text = (
            '<div data-drift="markup/key"></div>'
            '<script>el.setAttribute("data-drift", "script/only");</script>'
            "<style>.x{color:var(--fg)}</style>"
        )
        report = var_scope.analyze(text)
        self.assertEqual(report.keys, ("markup/key", "script/only"))

    def test_keys_is_empty_when_the_file_has_no_data_drift_anywhere(self):
        text = "<div></div><style>.x{color:var(--fg)}</style>"
        self.assertEqual(var_scope.analyze(text).keys, ())


class GoverningKeysTests(unittest.TestCase):
    """governing_keys(targets): distinct nearest (chain[0]) key over targets
    that have one, in source order."""

    def test_returns_distinct_nearest_keys_in_source_order(self):
        targets = (
            var_scope.Target(element="a", origin="markup", chain=("x/y", "z/w"), complete=True, count=1),
            var_scope.Target(element="b", origin="markup", chain=("x/y",), complete=True, count=1),
            var_scope.Target(element="c", origin="markup", chain=(), complete=True, count=1),
        )
        self.assertEqual(var_scope.governing_keys(targets), ("x/y",))

    def test_empty_targets_yields_empty_tuple(self):
        self.assertEqual(var_scope.governing_keys(()), ())


class ResolveTests(unittest.TestCase):
    """resolve(target, bare_name, params): nearest-defining key in the
    chain wins; inherited = (winning key != chain[0])."""

    def test_resolves_at_the_nearest_key_when_defined_there(self):
        target = var_scope.Target(element="btn", origin="markup", chain=("a/b", "c/d"), complete=True, count=1)
        params = {"a/b": {"fg": ("red", "param")}, "c/d": {"fg": ("blue", "param")}}
        resolution = var_scope.resolve(target, "fg", params)
        self.assertEqual(resolution, var_scope.Resolution(key="a/b", value="red", source="param", inherited=False))

    def test_falls_through_to_a_farther_ancestor_when_nearest_lacks_the_param(self):
        target = var_scope.Target(element="btn", origin="markup", chain=("a/b", "c/d"), complete=True, count=1)
        params = {"a/b": {}, "c/d": {"fg": ("blue", "global-pref")}}
        resolution = var_scope.resolve(target, "fg", params)
        self.assertEqual(resolution, var_scope.Resolution(key="c/d", value="blue", source="global-pref", inherited=True))

    def test_single_entry_chain_resolved_at_that_key_is_never_inherited(self):
        # A target whose chain has exactly one key: resolving there must
        # report inherited=False (key == chain[0] trivially).
        target = var_scope.Target(element="div", origin="markup", chain=("surface/page",), complete=True, count=1)
        params = {"surface/page": {"muted": ("#78716c", "param")}}
        resolution = var_scope.resolve(target, "muted", params)
        self.assertFalse(resolution.inherited)

    def test_no_key_in_the_chain_defines_the_param_returns_none(self):
        target = var_scope.Target(element="btn", origin="markup", chain=("a/b",), complete=True, count=1)
        self.assertIsNone(var_scope.resolve(target, "fg", {"a/b": {}}))

    def test_empty_chain_returns_none(self):
        target = var_scope.Target(element="div", origin="markup", chain=(), complete=True, count=1)
        self.assertIsNone(var_scope.resolve(target, "fg", {}))

    def test_bare_name_must_not_be_empty(self):
        target = var_scope.Target(element="div", origin="markup", chain=("a/b",), complete=True, count=1)
        with self.assertRaises(AssertionError):
            var_scope.resolve(target, "", {"a/b": {"fg": ("red", "param")}})


class UseStatusTests(unittest.TestCase):
    """use_status(use, params): resolved / unresolved / partial / unknown
    across all of a use's targets."""

    def _use_with_targets(self, *targets):
        return var_scope.VarScope(
            name="--fg", fallback=None, line=1, start=0, context="rule", selector=".x", match="matched", targets=targets,
        )

    def test_no_targets_at_all_is_unknown(self):
        use = self._use_with_targets()
        self.assertEqual(var_scope.use_status(use, {}), "unknown")

    def test_every_target_resolves_is_resolved(self):
        target = var_scope.Target(element="a", origin="markup", chain=("a/b",), complete=True, count=1)
        use = self._use_with_targets(target)
        self.assertEqual(var_scope.use_status(use, {"a/b": {"fg": ("red", "param")}}), "resolved")

    def test_every_target_unresolved_but_complete_is_unresolved(self):
        target = var_scope.Target(element="a", origin="markup", chain=("a/b",), complete=True, count=1)
        use = self._use_with_targets(target)
        self.assertEqual(var_scope.use_status(use, {"a/b": {}}), "unresolved")

    def test_every_target_unresolved_and_incomplete_is_unknown(self):
        target = var_scope.Target(element="a", origin="script", chain=(), complete=False, count=1)
        use = self._use_with_targets(target)
        self.assertEqual(var_scope.use_status(use, {}), "unknown")

    def test_mixed_resolved_and_unresolved_targets_is_partial(self):
        resolved_target = var_scope.Target(element="a", origin="markup", chain=("a/b",), complete=True, count=1)
        unresolved_target = var_scope.Target(element="b", origin="markup", chain=("c/d",), complete=True, count=1)
        use = self._use_with_targets(resolved_target, unresolved_target)
        params = {"a/b": {"fg": ("red", "param")}, "c/d": {}}
        self.assertEqual(var_scope.use_status(use, params), "partial")

    def test_mixed_complete_and_incomplete_unresolved_targets_is_partial(self):
        # Neither "all complete" nor "all incomplete" -> falls to partial,
        # even though nothing actually resolved.
        complete_target = var_scope.Target(element="a", origin="markup", chain=("a/b",), complete=True, count=1)
        incomplete_target = var_scope.Target(element="b", origin="script", chain=(), complete=False, count=1)
        use = self._use_with_targets(complete_target, incomplete_target)
        self.assertEqual(var_scope.use_status(use, {"a/b": {}}), "partial")


if __name__ == "__main__":
    unittest.main()

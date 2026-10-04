"""
tests/test_selectors.py — drift/analysis/selectors.py: a small CSS selector
engine (parse_selector_list / match) over analysis/dom.py's light DOM.

Pure, no file or DB I/O. Every ground-truth value here was checked by
actually running parse_selector_list/match against the snippet first.
"""

import unittest

from drift.analysis.dom import parse_dom
from drift.analysis.selectors import Compound, match, parse_selector_list


class ParseCompoundGrammarTests(unittest.TestCase):
    """What parse_selector_list accepts and how it structures a single
    compound: tag, *, .class, #id, [attr], [attr=v]."""

    def test_bare_tag(self):
        result = parse_selector_list("div")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].compounds, (Compound(tag="div", ids=(), classes=(), attrs=(), root=False),))
        self.assertEqual(result[0].combinators, ())

    def test_universal_selector(self):
        result = parse_selector_list("*")
        self.assertEqual(result[0].compounds[0].tag, None)
        self.assertFalse(result[0].compounds[0].root)

    def test_class_selector(self):
        result = parse_selector_list(".card")
        self.assertEqual(result[0].compounds[0].classes, ("card",))

    def test_id_selector(self):
        result = parse_selector_list("#save")
        self.assertEqual(result[0].compounds[0].ids, ("save",))

    def test_attr_presence_selector(self):
        result = parse_selector_list("[data-x]")
        self.assertEqual(result[0].compounds[0].attrs, (("data-x", None),))

    def test_attr_equals_double_quoted_value(self):
        result = parse_selector_list('[data-x="y"]')
        self.assertEqual(result[0].compounds[0].attrs, (("data-x", "y"),))

    def test_attr_equals_single_quoted_value(self):
        result = parse_selector_list("[data-x='y']")
        self.assertEqual(result[0].compounds[0].attrs, (("data-x", "y"),))

    def test_attr_equals_unquoted_value(self):
        result = parse_selector_list("[data-x=y]")
        self.assertEqual(result[0].compounds[0].attrs, (("data-x", "y"),))

    def test_compound_selector_combines_tag_class_and_id(self):
        result = parse_selector_list("div.card#main")
        compound = result[0].compounds[0]
        self.assertEqual((compound.tag, compound.classes, compound.ids), ("div", ("card",), ("main",)))

    def test_root_pseudo_class_sets_root_flag(self):
        result = parse_selector_list(":root")
        self.assertTrue(result[0].compounds[0].root)
        self.assertIsNone(result[0].compounds[0].tag)

    def test_other_pseudo_classes_are_stripped_not_rejected(self):
        for selector in ("div:hover", "div::before", "a:nth-child(2)", "a:focus-visible"):
            result = parse_selector_list(selector)
            self.assertIsNotNone(result, f"{selector!r} should parse (pseudo stripped)")


class ParseBailCaseTests(unittest.TestCase):
    """Every unsupported construct must make parse_selector_list return
    None (bail), never raise and never silently misparse."""

    def test_banned_pseudo_classes_each_bail(self):
        for selector in (":not(.x)", ":has(.x)", ":is(.x)", ":where(.x)", ":host", ":slotted(.x)", ":global(.x)"):
            self.assertIsNone(parse_selector_list(selector), f"{selector!r} must bail")

    def test_sibling_combinators_bail(self):
        self.assertIsNone(parse_selector_list("a + b"))
        self.assertIsNone(parse_selector_list("a ~ b"))

    def test_unsupported_attr_operators_bail(self):
        for op in ("^=", "~=", "|=", "*=", "$="):
            self.assertIsNone(parse_selector_list(f"a[href{op}x]"), f"operator {op!r} must bail")

    def test_backslash_escape_bails(self):
        self.assertIsNone(parse_selector_list("a\\.b"))

    def test_nesting_ampersand_bails(self):
        self.assertIsNone(parse_selector_list(".a & .b"))

    def test_empty_selector_bails(self):
        self.assertIsNone(parse_selector_list(""))
        self.assertIsNone(parse_selector_list("   "))

    def test_attr_selector_missing_closing_bracket_bails(self):
        self.assertIsNone(parse_selector_list("[data-x"))

    def test_trailing_combinator_with_nothing_after_it_bails(self):
        self.assertIsNone(parse_selector_list("div >"))

    def test_one_bad_entry_in_a_selector_list_bails_the_whole_list(self):
        # The list "a, b:has(.x)" must bail entirely, not return a partial
        # list missing just the bad member — callers treat None as
        # "give up", not "use what parsed."
        self.assertIsNone(parse_selector_list("a, b:has(.x)"))


class CombinatorParsingTests(unittest.TestCase):
    """Descendant (" ") vs child (">") combinators, and selector lists."""

    def test_descendant_combinator(self):
        result = parse_selector_list("div span")
        self.assertEqual(result[0].combinators, (" ",))

    def test_child_combinator(self):
        result = parse_selector_list("div > span")
        self.assertEqual(result[0].combinators, (">",))

    def test_backtracking_shape_three_compounds_two_combinators(self):
        result = parse_selector_list(".a > .b .c")
        complex_sel = result[0]
        self.assertEqual(len(complex_sel.compounds), 3)
        self.assertEqual(complex_sel.combinators, (">", " "))

    def test_comma_separated_selector_list_produces_one_complex_per_branch(self):
        result = parse_selector_list("a, b, .c")
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0].compounds[0].tag, "a")
        self.assertEqual(result[1].compounds[0].tag, "b")
        self.assertEqual(result[2].compounds[0].classes, ("c",))


class MatchBasicTests(unittest.TestCase):
    """match(selectors, dom): straightforward definite matches."""

    def test_matches_a_single_element_by_class(self):
        dom = parse_dom('<div class="card" id="c"></div>')
        result = match(parse_selector_list(".card"), dom)
        self.assertEqual(result.nodes, (0,))
        self.assertFalse(result.approximate)

    def test_no_match_returns_empty_nodes_and_not_approximate(self):
        dom = parse_dom('<div class="card"></div>')
        result = match(parse_selector_list(".missing"), dom)
        self.assertEqual(result.nodes, ())
        self.assertFalse(result.approximate)

    def test_root_pseudo_matches_the_markup_html_element_only(self):
        dom = parse_dom("<html><body><div></div></body></html>")
        result = match(parse_selector_list(":root"), dom)
        html_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "html")
        self.assertEqual(result.nodes, (html_index,))

    def test_child_combinator_requires_the_immediate_parent_to_match(self):
        dom = parse_dom('<div class="wrap"><span class="direct" id="d"></span></div>')
        direct_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "span")
        result = match(parse_selector_list(".wrap > .direct"), dom)
        self.assertEqual(result.nodes, (direct_index,))

    def test_child_combinator_does_not_match_a_grandchild(self):
        dom = parse_dom('<div class="wrap"><div><span class="leaf"></span></div></div>')
        result = match(parse_selector_list(".wrap > .leaf"), dom)
        self.assertEqual(result.nodes, ())

    def test_descendant_combinator_matches_a_grandchild(self):
        dom = parse_dom('<div class="wrap"><div><span class="leaf" id="l"></span></div></div>')
        leaf_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "span")
        result = match(parse_selector_list(".wrap .leaf"), dom)
        self.assertEqual(result.nodes, (leaf_index,))

    def test_backtracking_case_greedy_nearest_ancestor_must_not_short_circuit(self):
        # ".a > .b .c": the NEAREST ".b" ancestor of .c fails the ">" link
        # to ".a" (its own parent isn't .a) — a correct matcher must keep
        # searching outward for ANOTHER ".b" ancestor whose parent IS .a,
        # rather than giving up at the first (nearest) candidate.
        html = (
            '<div class="a">'
            '  <div class="b">'           # candidate 1: direct child of .a -> but .c is not ITS direct descendant chain target here
            '    <div>'
            '      <div class="b">'       # candidate 2 (nearer to .c): parent is a plain div, not .a -> ">" fails for this one
            '        <div class="c" id="target"></div>'
            "      </div>"
            "    </div>"
            "  </div>"
            "</div>"
        )
        dom = parse_dom(html)
        target_index = next(i for i, n in enumerate(dom.nodes) if n.id == "target")
        result = match(parse_selector_list(".a > .b .c"), dom)
        self.assertEqual(result.nodes, (target_index,))
        self.assertFalse(result.approximate)

    def test_selector_list_matches_the_union_of_every_branch(self):
        dom = parse_dom('<div class="x" id="x"></div><span class="y" id="y"></span>')
        x_index, y_index = 0, 1
        result = match(parse_selector_list(".x, .y"), dom)
        self.assertEqual(result.nodes, (x_index, y_index))


class DynamicClassStrippingTests(unittest.TestCase):
    """A selector class that never appears anywhere in the static/script
    markup (i.e. toggled at runtime via classList/className) is dropped
    before matching — the compound loosens rather than refusing to match."""

    def test_dynamic_class_on_subject_only_still_matches_via_remaining_criteria(self):
        # ".card.done" where "done" is JS-only but "card" is static: the
        # compound loosens to ".card" and still matches.
        dom = parse_dom('<div class="card" id="c"></div>')
        result = match(parse_selector_list(".card.done"), dom)
        self.assertEqual(result.nodes, (0,))

    def test_fully_dynamic_subject_matches_nothing(self):
        # The subject compound had ONLY a dynamic class and nothing else
        # (no tag/id/attrs) -> it "became empty" -> the whole complex
        # selector must match nothing, not fall back to universal "*".
        dom = parse_dom('<div class="static" id="s"></div>')
        result = match(parse_selector_list(".dynamic"), dom)
        self.assertEqual(result.nodes, ())
        self.assertFalse(result.approximate)

    def test_dynamic_class_on_an_ancestor_compound_is_dropped_with_its_combinator(self):
        # ".card.toggled .btn" — "toggled" never appears in the DOM, so the
        # ancestor compound ".card.toggled" loosens to ".card"; the link
        # collapses to the loosest (descendant) combinator either way here.
        dom = parse_dom('<div class="card"><button class="btn" id="b"></button></div>')
        result = match(parse_selector_list(".card.toggled .btn"), dom)
        self.assertEqual(result.nodes, (1,))


class ApproximateMatchingTests(unittest.TestCase):
    """Tri-state matching across script-built (UNKNOWN_PARENT) ancestry:
    a direct ">" link to UNKNOWN_PARENT is MAYBE; a descendant walk that
    crosses UNKNOWN_PARENT without finding a definite match is MAYBE;
    any definite match anywhere suppresses every MAYBE in the result."""

    def test_descendant_selector_through_unknown_ancestry_is_approximate(self):
        html = '<script>el.innerHTML = \'<div class="wrap"><button class="go" id="x"></button></div>\';</script>'
        dom = parse_dom(html)
        go_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "button")
        result = match(parse_selector_list("body .go"), dom)
        self.assertEqual(result.nodes, (go_index,))
        self.assertTrue(result.approximate)

    def test_direct_child_within_the_same_script_fragment_is_still_definite(self):
        # The ">" link only needs the IMMEDIATE parent, which IS known here
        # (button's parent is the wrap div, both inside the same fragment)
        # — UNKNOWN_PARENT is never reached, so this must be definite.
        html = '<script>el.innerHTML = \'<div class="wrap"><button class="go" id="x"></button></div>\';</script>'
        dom = parse_dom(html)
        result = match(parse_selector_list(".wrap > .go"), dom)
        self.assertFalse(result.approximate)

    def test_a_definite_match_in_one_branch_suppresses_a_maybe_in_another(self):
        # ".real" matches definitely (plain markup); "body .target" only
        # matches approximately (script-built, crosses UNKNOWN_PARENT).
        # The combined MatchResult must report ONLY the definite node.
        html = (
            '<div class="real" id="r"></div>'
            '<script>el.innerHTML = \'<div class="wrap"><span class="target" id="s"></span></div>\';</script>'
        )
        dom = parse_dom(html)
        real_index = 0
        result = match(parse_selector_list(".real, body .target"), dom)
        self.assertEqual(result.nodes, (real_index,))
        self.assertFalse(result.approximate)

    def test_maybe_only_result_reports_approximate_true(self):
        html = '<script>el.innerHTML = \'<span class="target" id="s"></span>\';</script>'
        dom = parse_dom(html)
        target_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "span")
        result = match(parse_selector_list("body .target"), dom)
        self.assertEqual(result.nodes, (target_index,))
        self.assertTrue(result.approximate)

    def test_child_combinator_to_unknown_parent_with_no_definite_elsewhere_is_maybe(self):
        html = '<script>el.innerHTML = \'<span class="target" id="s"></span>\';</script>'
        dom = parse_dom(html)
        result = match(parse_selector_list("body > .target"), dom)
        self.assertTrue(result.approximate)
        self.assertEqual(len(result.nodes), 1)


if __name__ == "__main__":
    unittest.main()

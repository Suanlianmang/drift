"""
tests/test_normalize_rule_blocks.py — drift/analysis/normalize.py's additions
from commit f6b6ec7: VarCall / find_var_calls (the shared basis find_var_uses
and find_var_fallbacks now derive from — those two already have thorough
coverage in tests/test_normalize.py) and RuleBlock / css_rule_blocks (new).

Pure str -> result functions, no file or DB I/O.
"""

import unittest

from drift.analysis.normalize import RuleBlock, VarCall, css_rule_blocks, find_var_calls


class FindVarCallsTests(unittest.TestCase):
    """find_var_calls: the shared superset find_var_uses/find_var_fallbacks
    are now just filters/projections over. Exact span/line correctness
    matters here because var_scope.py keys every lookup off call.start."""

    def test_returns_a_var_call_with_exact_span_over_the_var_token(self):
        text = "<style>\na{color:var(--x, red);}\n</style>"
        calls = find_var_calls(text)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertIsInstance(call, VarCall)
        self.assertEqual(text[call.start:call.end], "var(--x, red)")
        self.assertEqual((call.name, call.fallback, call.line), ("--x", "red", 2))

    def test_no_fallback_call_has_fallback_none(self):
        calls = find_var_calls("<style>a{color:var(--fg);}</style>")
        self.assertEqual(calls[0].fallback, None)

    def test_calls_are_sorted_by_start_offset_across_regions(self):
        text = '<div style="a:var(--z, 1)"></div><style>b{c:var(--a, 2)}</style>'
        calls = find_var_calls(text)
        starts = [c.start for c in calls]
        self.assertEqual(starts, sorted(starts))

    def test_every_call_start_points_at_a_var_token(self):
        text = "<style>a{color:var(--a); border:VAR(--b, red);}</style>"
        calls = find_var_calls(text)
        for call in calls:
            self.assertEqual(text[call.start:call.start + 4].lower(), "var(")

    def test_outside_css_regions_yields_no_calls(self):
        self.assertEqual(find_var_calls("<p>var(--x) is just text here</p>"), [])


class CssRuleBlocksBasicTests(unittest.TestCase):
    """css_rule_blocks: flat list of (prelude, start, end) body spans for
    every rule/at-rule inside <style> regions."""

    def test_simple_rule_yields_one_block_with_normalized_prelude(self):
        text = "<style>.a{color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].prelude, ".a")
        self.assertEqual(text[blocks[0].start:blocks[0].end], "color:red;")

    def test_prelude_whitespace_is_collapsed(self):
        text = "<style>.a   ,   .b\n{color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(blocks[0].prelude, ".a , .b")

    def test_style_attr_is_not_scanned_for_rule_blocks(self):
        # css_rule_blocks only looks at <style> regions — style="" attrs
        # have no selector/rule to speak of.
        text = '<div style="color:var(--x, red)"></div>'
        self.assertEqual(css_rule_blocks(text), [])

    def test_offsets_are_absolute_into_the_original_document_not_region_relative(self):
        text = "<p>padding text here</p><style>.a{color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(text[blocks[0].start:blocks[0].end], "color:red;")
        self.assertGreater(blocks[0].start, len("<p>padding text here</p><style>"))

    def test_multiple_style_blocks_each_contribute_their_own_rule_blocks(self):
        text = "<style>.a{color:red;}</style><p>x</p><style>.b{color:blue;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual([b.prelude for b in blocks], [".a", ".b"])
        self.assertEqual(text[blocks[1].start:blocks[1].end], "color:blue;")


class CssRuleBlocksAtRuleTests(unittest.TestCase):
    """@media/@supports/@container/@layer are transparent — their children
    become their own top-level RuleBlocks. Every other at-rule becomes one
    opaque (prelude=None) block covering its whole body."""

    def test_media_query_children_are_parsed_as_their_own_blocks_not_folded(self):
        text = "<style>@media (max-width:600px){ .a{color:red;} }</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].prelude, ".a")

    def test_supports_is_also_transparent(self):
        text = "<style>@supports (display:grid){ .a{color:red;} }</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual([b.prelude for b in blocks], [".a"])

    def test_keyframes_is_opaque_one_block_prelude_none(self):
        text = "<style>@keyframes spin{ from{opacity:0;} to{opacity:1;} }</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertIsNone(blocks[0].prelude)
        self.assertIn("from{opacity:0;}", text[blocks[0].start:blocks[0].end])

    def test_font_face_is_opaque(self):
        text = "<style>@font-face{font-family:'X'; src:url(a.woff);}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertIsNone(blocks[0].prelude)

    def test_nested_media_block_inside_a_rule_is_still_parsed_transparently(self):
        # @media nested doesn't change the transparency rule.
        text = "<style>@media screen { @media (min-width:1px){ .a{color:red;} } }</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual([b.prelude for b in blocks], [".a"])


class CssRuleBlocksNestingTests(unittest.TestCase):
    """Native CSS nesting: a "{" found inside a plain rule's own declaration
    body becomes an inner opaque RuleBlock(prelude=None) — a var() in there
    resolves against no selector ("unsupported"), per var_scope.py."""

    def test_native_nesting_inner_block_has_prelude_none(self):
        text = "<style>.a{ color:red; .b{ color:blue; } }</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 2)
        outer, inner = blocks
        self.assertEqual(outer.prelude, ".a")
        self.assertIsNone(inner.prelude)
        self.assertEqual(text[inner.start:inner.end].strip(), "color:blue;")

    def test_outer_block_span_still_covers_the_full_body_including_the_nested_part(self):
        text = "<style>.a{ color:red; .b{ color:blue; } }</style>"
        outer = css_rule_blocks(text)[0]
        self.assertIn(".b{ color:blue; }", text[outer.start:outer.end])


class CssRuleBlocksCommentsAndStringsTests(unittest.TestCase):
    """Braces inside CSS comments or quoted strings must not be mistaken
    for real block delimiters."""

    def test_brace_inside_a_quoted_string_is_not_a_block_delimiter(self):
        text = "<style>.a{ content: '{'; color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].prelude, ".a")
        self.assertIn("content: '{'", text[blocks[0].start:blocks[0].end])

    def test_brace_inside_a_comment_is_not_a_block_delimiter(self):
        text = "<style>.a{ /* } */ color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].prelude, ".a")

    def test_comment_inside_the_prelude_is_stripped_from_the_normalized_text(self):
        text = "<style>.a /* comment */ .b{color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(blocks[0].prelude, ".a .b")


class CssRuleBlocksEdgeCaseTests(unittest.TestCase):
    """Boundary/anomaly conditions: empty style, no rules, unterminated
    block, statement-only at-rule (no body)."""

    def test_empty_style_block_yields_no_rule_blocks(self):
        self.assertEqual(css_rule_blocks("<style></style>"), [])

    def test_no_style_block_at_all_yields_no_rule_blocks(self):
        self.assertEqual(css_rule_blocks("<p>hello</p>"), [])

    def test_at_rule_with_no_body_eg_import_does_not_create_a_rule_block(self):
        text = "<style>@import url(foo.css); .a{color:red;}</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual([b.prelude for b in blocks], [".a"])

    def test_unterminated_block_still_returns_a_block_covering_to_the_region_end(self):
        # A malformed/truncated rule body (missing closing "}", but the
        # <style> tag itself IS closed so the region is still found) must
        # not crash — the RuleBlock's end falls back to the region end.
        text = "<style>.a{color:red;</style>"
        blocks = css_rule_blocks(text)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].prelude, ".a")
        self.assertEqual(blocks[0].end, text.index("</style>"))

    def test_results_sorted_by_start_offset(self):
        text = "<style>.b{color:blue;} .a{color:red;}</style>"
        blocks = css_rule_blocks(text)
        starts = [b.start for b in blocks]
        self.assertEqual(starts, sorted(starts))


if __name__ == "__main__":
    unittest.main()

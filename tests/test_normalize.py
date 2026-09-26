"""
tests/test_normalize.py — analysis/normalize.py, the pure string-normalization
helpers shared by lint.py and promote.py. No DB, no file I/O: unittest.TestCase
directly, no scratch DB fixture needed.
"""

import unittest

from drift.analysis.normalize import (
    VarFallback,
    VarUse,
    css_regions,
    find_raw_hex,
    find_root_custom_properties,
    find_var_fallbacks,
    find_var_uses,
    is_hex_color,
    normalize_target,
    normalize_value,
    parse_custom_properties,
)


class NormalizeValueTests(unittest.TestCase):
    def test_lowercases_and_strips(self):
        self.assertEqual(normalize_value("  Bold  "), "bold")

    def test_collapses_internal_whitespace(self):
        self.assertEqual(normalize_value("a   b\tc\nd"), "a b c d")

    def test_empty_string_stays_empty(self):
        self.assertEqual(normalize_value(""), "")

    def test_non_str_input_raises(self):
        # Guards against a caller accidentally passing an int/None delta value.
        with self.assertRaises(AssertionError):
            normalize_value(123)

    def test_normalize_target_matches_normalize_value(self):
        # Documented as "the identical transform under a separate name" —
        # this test is the contract that keeps the two from silently
        # diverging in a future edit.
        self.assertEqual(normalize_target("  Foo  Bar "), normalize_value("  Foo  Bar "))


class FindRawHexTests(unittest.TestCase):
    def test_finds_hex_in_plain_markup(self):
        self.assertEqual(find_raw_hex('<div style="color:#ff0000">'), ["#ff0000"])

    def test_finds_short_and_long_hex_forms(self):
        text = "a #abc b #aabbccdd c #abcd"
        self.assertEqual(find_raw_hex(text), ["#abc", "#aabbccdd", "#abcd"])

    def test_excludes_hex_used_as_a_custom_property_declaration_value(self):
        # This is the token *definition* (e.g. tokens.css), not a violation.
        text = "--brand-color: #336699; .foo { color: #336699; }"
        found = find_raw_hex(text)
        # The declaration's own hex is excluded; the raw use outside a
        # declaration is still flagged.
        self.assertEqual(found, ["#336699"])

    def test_no_hex_present_returns_empty_list(self):
        self.assertEqual(find_raw_hex("<div>no colors here</div>"), [])

    def test_two_char_short_hex_not_matched(self):
        # #ab is below the 3-digit minimum in _RE_HEX ({3,8}) — must not match.
        self.assertEqual(find_raw_hex("#ab"), [])

    def test_hex_inside_var_fallback_is_excluded(self):
        # var-fallback (lint.py's check_var_fallback) already reports this
        # hex via find_var_fallbacks — no-raw-hex must not double-flag it.
        text = '<div style="color:var(--x, #fff)"></div>'
        self.assertEqual(find_raw_hex(text), [])

    def test_hex_outside_var_fallback_in_same_document_is_still_found(self):
        # The fallback dedupe must be scoped to the fallback span only, not
        # blanket-suppress every hex once any var() fallback exists.
        text = '<div style="color:var(--x, #fff); background:#123456"></div>'
        self.assertEqual(find_raw_hex(text), ["#123456"])

    def test_html_numeric_entity_is_not_matched_as_hex(self):
        # Regression: _RE_HEX used to match the digits of &#8942; (an HTML
        # numeric character entity) as a bogus "#8942" hex literal. The
        # (?<!&) lookbehind fixes this — a real hex color is never preceded
        # by "&".
        self.assertEqual(find_raw_hex("<p>&#8942;</p>"), [])

    def test_custom_property_value_that_is_itself_a_var_fallback_is_excluded(self):
        # Excluded twice over: it's both a custom-property declaration value
        # (_RE_CUSTOM_PROP_DECL) and inside a var() fallback span — either
        # exclusion alone would suffice, but both must hold true together.
        text = "<style>--x: var(--y, #fff);</style>"
        self.assertEqual(find_raw_hex(text), [])

    def test_overlapping_custom_prop_decl_and_var_fallback_spans_still_exclude_correctly(self):
        # find_raw_hex merges the custom-prop-decl spans and the var-fallback
        # spans (_merge_spans) before doing its bisect lookup. This is the
        # case the merge exists for: the SAME hex literal is covered by both
        # the "--x: var(--y, #fff);" declaration span and the
        # "var(--y, #fff)" fallback span — an unmerged/naive bisect over two
        # overlapping-but-unmerged spans could miss it depending on which
        # span sorts first. A hex outside both spans must still be found.
        text = "<style>--x: var(--y, #fff); .a{color:#123456}</style>"
        self.assertEqual(find_raw_hex(text), ["#123456"])

    def test_adjacent_touching_exclusion_spans_still_exclude_correctly(self):
        # Two back-to-back custom-property declarations, each wrapping a
        # var() fallback with its own hex — the declaration spans butt up
        # against each other (touching, not overlapping). _merge_spans must
        # treat "touching" as mergeable so a hex sitting exactly at a span
        # boundary is not miscounted as outside every span. A hex clearly
        # outside all of them must still be found.
        text = "<style>--a: var(--b, #111);--c: var(--d, #222);.z{color:#999999}</style>"
        self.assertEqual(find_raw_hex(text), ["#999999"])


class FindRootCustomPropertiesTests(unittest.TestCase):
    def test_single_root_block(self):
        css = ":root { --brand: blue; --spacing: 8px; }"
        self.assertEqual(sorted(find_root_custom_properties(css)), ["--brand", "--spacing"])

    def test_multiple_root_blocks_are_all_collected(self):
        css = ":root { --a: 1; } body { color: red; } :root { --b: 2; }"
        self.assertEqual(sorted(find_root_custom_properties(css)), ["--a", "--b"])

    def test_no_root_block_returns_empty_list(self):
        css = ".foo { --local: 1; color: red; }"
        self.assertEqual(find_root_custom_properties(css), [])

    def test_custom_property_outside_root_is_not_flagged(self):
        # A custom property scoped to a normal selector duplicates nothing
        # global — only :root-scoped declarations are drift's concern.
        css = ":root { --ok: 1; } .card { --local-only: 2; }"
        self.assertEqual(find_root_custom_properties(css), ["--ok"])

    def test_root_selector_is_case_insensitive(self):
        css = ":ROOT { --shouty: 1; }"
        self.assertEqual(find_root_custom_properties(css), ["--shouty"])

    def test_root_block_with_no_custom_properties_returns_empty(self):
        css = ":root { color: red; }"
        self.assertEqual(find_root_custom_properties(css), [])


class IsHexColorTests(unittest.TestCase):
    def test_valid_six_digit_hex(self):
        self.assertTrue(is_hex_color("#aabbcc"))

    def test_valid_three_digit_hex(self):
        self.assertTrue(is_hex_color("#abc"))

    def test_rejects_non_hex_word(self):
        self.assertFalse(is_hex_color("red"))

    def test_rejects_hex_with_trailing_garbage(self):
        # fullmatch requires the *entire* (stripped) string to be the hex
        # literal — trailing junk must not pass.
        self.assertFalse(is_hex_color("#abcdef;"))

    def test_strips_surrounding_whitespace_before_matching(self):
        self.assertTrue(is_hex_color("  #abcdef  "))


class ParseCustomPropertiesTests(unittest.TestCase):
    def test_parses_multiple_declarations(self):
        result = parse_custom_properties("--a: 1px; --b: red;")
        self.assertEqual(result, {"a": "1px", "b": "red"})

    def test_last_declaration_missing_trailing_semicolon(self):
        result = parse_custom_properties("--a: 1px; --b: red")
        self.assertEqual(result, {"a": "1px", "b": "red"})

    def test_empty_style_string_returns_empty_dict(self):
        self.assertEqual(parse_custom_properties(""), {})

    def test_ignores_non_custom_property_declarations(self):
        result = parse_custom_properties("color: red; --a: 1px;")
        self.assertEqual(result, {"a": "1px"})


class CssRegionsTests(unittest.TestCase):
    def test_multiple_style_blocks_and_style_attrs_all_collected(self):
        text = '<style>a{color:red}</style><div style="x:y"></div><style>b{color:blue}</style>'
        regions = css_regions(text)
        # One region per <style> body plus one per style="..." attribute value.
        self.assertEqual(len(regions), 3)

    def test_script_tag_contents_are_masked_out(self):
        # A <script> that builds HTML/CSS-looking text as a JS string (e.g.
        # `document.write("<style>...</style>")` or a `style="..."` inside a
        # quoted JS string) must never be mistaken for a real CSS region —
        # script bodies are masked to spaces before regions are searched for.
        text = '<script>document.write("<style>body{color:red}</style>");</script><div style="a:b"></div>'
        regions = css_regions(text)
        self.assertEqual(len(regions), 1)
        start, end = regions[0]
        self.assertEqual(text[start:end], "a:b")

    def test_offsets_index_the_original_text_not_the_masked_copy(self):
        # Masking replaces <script>/<!-- --> bodies with equal-length runs of
        # spaces specifically so offsets found in the masked copy still point
        # at the right substring of the ORIGINAL text.
        text = '<!-- a comment --><style>hello</style>'
        regions = css_regions(text)
        self.assertEqual(len(regions), 1)
        start, end = regions[0]
        self.assertEqual(text[start:end], "hello")

    def test_no_css_regions_returns_empty_list(self):
        self.assertEqual(css_regions("<p>plain text, no style anywhere</p>"), [])

    def test_regions_are_returned_sorted_by_start(self):
        # style attr appears before the <style> block in source order here —
        # css_regions must still return them start-ascending.
        text = '<div style="a:1"></div><style>b{c:2}</style>'
        regions = css_regions(text)
        self.assertEqual(regions, sorted(regions))


class FindVarFallbacksTests(unittest.TestCase):
    def test_var_with_fallback_in_style_block_is_found(self):
        text = "<style>a{color:var(--x, red);}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        fb = results[0]
        self.assertIsInstance(fb, VarFallback)
        self.assertEqual(fb.name, "--x")
        self.assertEqual(fb.fallback, "red")
        self.assertEqual(fb.line, 1)
        # start/end must bracket exactly the "var(...)" call in the ORIGINAL text.
        self.assertEqual(text[fb.start:fb.end], "var(--x, red)")

    def test_var_without_fallback_is_not_flagged(self):
        text = "<style>a{color:var(--x);}</style>"
        self.assertEqual(find_var_fallbacks(text), [])

    def test_whitespace_around_name_and_fallback_is_tolerated(self):
        text = "<style>a{margin:var( --x , 8px );}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "--x")
        self.assertEqual(results[0].fallback, "8px")

    def test_uppercase_var_call_is_flagged_case_insensitively(self):
        text = "<style>a{color:VAR(--x, red);}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].fallback, "red")

    def test_trailing_comma_with_no_fallback_text_yields_empty_string(self):
        text = "<style>a{color:var(--x,);}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].fallback, "")

    def test_nested_var_fallback_yields_both_outer_and_inner(self):
        # Outer fallback is the whole nested var() text (not recursed into);
        # the inner var() is found independently because the scan continues
        # from comma+1 (not close+1) after emitting the outer result.
        text = "<style>a{color:var(--a, var(--b, red));}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 2)
        outer, inner = results[0], results[1]
        self.assertEqual(outer.name, "--a")
        self.assertEqual(outer.fallback, "var(--b, red)")
        self.assertEqual(inner.name, "--b")
        self.assertEqual(inner.fallback, "red")

    def test_nested_var_without_inner_fallback_yields_only_outer(self):
        text = "<style>a{color:var(--a, var(--b));}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "--a")
        self.assertEqual(results[0].fallback, "var(--b)")

    def test_parens_inside_fallback_value_are_kept_whole(self):
        # rgba(...) inside the fallback must not be mistaken for the var()'s
        # own closing paren — depth-counting must track nested parens.
        text = "<style>a{box-shadow:var(--s, 0 1px rgba(0,0,0,.1));}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].fallback, "0 1px rgba(0,0,0,.1)")

    def test_var_inside_css_comment_is_not_flagged(self):
        text = "<style>/* var(--x, red) */</style>"
        self.assertEqual(find_var_fallbacks(text), [])

    def test_var_inside_css_string_literal_is_not_flagged(self):
        text = '<style>a::before{content:"var(--x, red)";}</style>'
        self.assertEqual(find_var_fallbacks(text), [])

    def test_var_inside_script_tag_is_not_flagged(self):
        text = '<script>var x = "var(--x, red)";</script>'
        self.assertEqual(find_var_fallbacks(text), [])

    def test_var_inside_html_comment_is_not_flagged(self):
        text = "<!-- var(--x, red) -->"
        self.assertEqual(find_var_fallbacks(text), [])

    def test_var_in_plain_body_text_outside_any_css_region_is_not_flagged(self):
        # find_var_fallbacks only scans css_regions — a var()-shaped string
        # sitting in ordinary page text is not CSS at all.
        text = "<p>plain text var(--x, red) more text</p>"
        self.assertEqual(find_var_fallbacks(text), [])

    def test_var_in_inline_style_attribute_double_quoted(self):
        text = '<div style="border:1px solid var(--border, #e7e5e4)"></div>'
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "--border")
        self.assertEqual(results[0].fallback, "#e7e5e4")

    def test_single_quoted_style_attr_with_double_quoted_content_still_parses(self):
        # The attr itself is single-quoted so a "Segoe UI" double-quoted
        # font-family value inside it doesn't terminate the attribute early.
        text = "<div style='font-family: \"Segoe UI\", var(--x, red)'></div>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "--x")
        self.assertEqual(results[0].fallback, "red")

    def test_data_style_attribute_is_not_treated_as_a_style_attribute(self):
        # The (?<![\\w-]) lookbehind in _RE_STYLE_ATTR_REGION must reject
        # "data-style=" — the "-" immediately before "style" disqualifies it.
        text = '<div data-style="var(--x, red)"></div>'
        self.assertEqual(find_var_fallbacks(text), [])

    def test_identifier_ending_in_var_is_not_mistaken_for_a_var_call(self):
        # "somevar(" contains the substring "var(" but is preceded by an
        # alnum char ("e") — must not be treated as a var() call.
        text = "<style>a{color:somevar(--x, red);}</style>"
        self.assertEqual(find_var_fallbacks(text), [])

    def test_unclosed_var_call_yields_no_result_and_does_not_raise(self):
        text = '<div style="color:var(--x, red"></div>'
        results = find_var_fallbacks(text)  # must not raise
        self.assertEqual(results, [])

    def test_result_span_always_starts_with_var_and_ends_with_close_paren(self):
        text = "<style>a{color:var(--x, red); margin:var(--y, 4px);}</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 2)
        for fb in results:
            snippet = text[fb.start:fb.end]
            self.assertTrue(snippet[:4].lower() == "var(")
            self.assertTrue(snippet.endswith(")"))

    def test_line_number_on_the_very_first_line_is_1(self):
        # bisect_right over an empty/pre-match newline_offsets list must
        # still resolve to line 1, not 0 or an off-by-one.
        text = "<style>var(--x, red)\nsecond line</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].line, 1)

    def test_line_number_counts_newlines_correctly_mid_document(self):
        text = "<style>line1\nline2 var(--x, red)\nline3\n</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].line, 2)

    def test_line_number_correct_after_a_trailing_newline_and_a_second_style_block(self):
        # Exercises the newline_offsets bisect across TWO separate CSS
        # regions in one document — the offsets table is built once for the
        # whole text, not reset per region.
        text = "<style>a{}</style>\n\n<style>\nb{color:var(--z, blue);}\n</style>"
        results = find_var_fallbacks(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].line, 4)

    def test_results_are_sorted_by_start_offset(self):
        text = '<div style="a:var(--z, 1)"></div><style>b{c:var(--a, 2)}</style>'
        results = find_var_fallbacks(text)
        starts = [fb.start for fb in results]
        self.assertEqual(starts, sorted(starts))


class FindVarUsesTests(unittest.TestCase):
    """find_var_uses(text): every var() call in CSS regions, WITH or without
    a fallback — the superset find_var_fallbacks is filtered from (both now
    share _find_var_calls_in_region internally).
    """

    def test_var_without_a_fallback_yields_fallback_none(self):
        # VarUse's convention: no comma at all -> fallback is None, not "".
        text = "<style>a{color:var(--fg);}</style>"
        results = find_var_uses(text)
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results[0], VarUse)
        self.assertEqual(results[0].name, "--fg")
        self.assertIsNone(results[0].fallback)

    def test_var_with_trailing_comma_and_no_fallback_text_yields_empty_string(self):
        # Distinguishing None ("no comma at all") from "" ("var(--x,)" — a
        # comma present but with nothing after it) is the whole point of
        # VarUse.fallback's documented convention.
        text = "<style>a{color:var(--fg,);}</style>"
        results = find_var_uses(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].fallback, "")

    def test_var_with_a_real_fallback_yields_that_fallback_text(self):
        text = "<style>a{color:var(--fg, red);}</style>"
        results = find_var_uses(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].fallback, "red")

    def test_mixed_fallback_and_no_fallback_calls_both_returned(self):
        # find_var_fallbacks would only return the second of these two —
        # find_var_uses must return both.
        text = "<style>a{color:var(--fg); border:var(--y, blue);}</style>"
        results = find_var_uses(text)
        self.assertEqual([(u.name, u.fallback) for u in results], [("--fg", None), ("--y", "blue")])

    def test_nested_fallback_var_calls_are_both_returned_in_source_order(self):
        # Same nested-scan behavior as find_var_fallbacks: the outer call's
        # fallback text is the whole inner "var(...)" (not recursed into
        # structurally), and the inner call is found independently because
        # the underlying scan continues from comma+1.
        text = "<style>a{color:var(--a, var(--b, red));}</style>"
        results = find_var_uses(text)
        self.assertEqual(len(results), 2)
        outer, inner = results
        self.assertEqual(outer.name, "--a")
        self.assertEqual(outer.fallback, "var(--b, red)")
        self.assertEqual(inner.name, "--b")
        self.assertEqual(inner.fallback, "red")

    def test_nested_var_without_its_own_fallback_still_returned(self):
        # The inner var(--b) here has no fallback of its own (None), while
        # the outer var(--a, var(--b)) does — both forms must appear.
        text = "<style>a{color:var(--a, var(--b));}</style>"
        results = find_var_uses(text)
        self.assertEqual([(u.name, u.fallback) for u in results], [("--a", "var(--b)"), ("--b", None)])

    def test_script_tag_contents_are_ignored_same_as_find_var_fallbacks(self):
        # find_var_uses scans the same css_regions() as find_var_fallbacks —
        # a var()-shaped string inside <script> is masked out, not CSS.
        text = '<script>var x = "var(--x, red)";</script>'
        self.assertEqual(find_var_uses(text), [])

    def test_var_in_plain_body_text_outside_css_is_ignored(self):
        text = "<p>plain text var(--x) more text</p>"
        self.assertEqual(find_var_uses(text), [])

    def test_no_css_regions_at_all_returns_empty_list(self):
        self.assertEqual(find_var_uses("<p>hello</p>"), [])

    def test_line_numbers_match_find_var_fallbacks_convention(self):
        text = "<style>\na{color:var(--x);}\nb{color:var(--y, red);}\n</style>"
        results = find_var_uses(text)
        self.assertEqual([(u.name, u.line) for u in results], [("--x", 2), ("--y", 3)])

    def test_results_sorted_by_position_across_multiple_regions(self):
        text = '<div style="a:var(--z, 1)"></div><style>b{c:var(--a)}</style>'
        results = find_var_uses(text)
        self.assertEqual([u.name for u in results], ["--z", "--a"])

    def test_uppercase_var_call_is_matched_case_insensitively(self):
        text = "<style>a{color:VAR(--x, red);}</style>"
        results = find_var_uses(text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "--x")


class FindVarFallbacksRegressionTests(unittest.TestCase):
    """Regression guard for the _find_var_fallbacks_in_region ->
    _find_var_calls_in_region refactor (introduced alongside find_var_uses):
    find_var_fallbacks must still return exactly the fallback-bearing subset
    of what find_var_uses finds, in the same order, with identical spans.
    """

    def test_find_var_fallbacks_is_exactly_the_fallback_bearing_subset_of_find_var_uses(self):
        text = (
            "<style>"
            "a{color:var(--no-fallback); border:var(--with-fallback, red);}"
            "b{margin:var(--nested, var(--inner, 4px));}"
            "</style>"
        )
        all_uses = find_var_uses(text)
        fallbacks = find_var_fallbacks(text)

        with_fallback_names = [u.name for u in all_uses if u.fallback is not None]
        self.assertEqual([fb.name for fb in fallbacks], with_fallback_names)
        # --no-fallback (fallback=None) must be absent from find_var_fallbacks entirely.
        self.assertNotIn("--no-fallback", [fb.name for fb in fallbacks])

    def test_find_var_fallbacks_still_excludes_the_var_without_fallback_case(self):
        # Pinning the exact scenario the refactor could most easily break:
        # a bare var(--x) sitting right next to a var(--y, z) with a
        # fallback in the same declaration block.
        text = "<style>a{color:var(--x); margin:var(--y, 4px);}</style>"
        fallbacks = find_var_fallbacks(text)
        self.assertEqual(len(fallbacks), 1)
        self.assertEqual(fallbacks[0].name, "--y")


if __name__ == "__main__":
    unittest.main()

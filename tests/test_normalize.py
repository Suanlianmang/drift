"""
tests/test_normalize.py — analysis/normalize.py, the pure string-normalization
helpers shared by lint.py and promote.py. No DB, no file I/O: unittest.TestCase
directly, no scratch DB fixture needed.
"""

import unittest

from drift.analysis.normalize import (
    find_raw_hex,
    find_root_custom_properties,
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


if __name__ == "__main__":
    unittest.main()

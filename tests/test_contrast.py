"""
tests/test_contrast.py — analysis/contrast.py: pure WCAG contrast-ratio math.

No DB, no file I/O.
"""

import unittest

from drift.analysis.contrast import (
    DEFAULT_PAIR_NAMES,
    check_pair,
    contrast_ratio,
    find_pairs_in_params,
    relative_luminance,
)


class RelativeLuminanceTests(unittest.TestCase):
    def test_black_is_zero_luminance(self):
        self.assertAlmostEqual(relative_luminance("#000000"), 0.0, places=6)

    def test_white_is_full_luminance(self):
        self.assertAlmostEqual(relative_luminance("#ffffff"), 1.0, places=6)

    def test_leading_hash_is_optional(self):
        self.assertEqual(relative_luminance("000000"), relative_luminance("#000000"))

    def test_rejects_short_hex_form(self):
        # Unlike normalize.is_hex_color (which accepts 3/4/6/8-digit forms),
        # relative_luminance requires exactly 6 hex digits — this documents
        # that intentional stricter boundary rather than assuming it.
        with self.assertRaises(AssertionError):
            relative_luminance("#fff")


class ContrastRatioTests(unittest.TestCase):
    def test_black_on_white_is_the_maximum_ratio_of_21(self):
        # The canonical WCAG reference value.
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0, places=2)

    def test_ratio_is_symmetric_regardless_of_argument_order(self):
        self.assertAlmostEqual(
            contrast_ratio("#123456", "#fedcba"), contrast_ratio("#fedcba", "#123456"), places=9
        )

    def test_identical_colors_have_a_ratio_of_one(self):
        self.assertAlmostEqual(contrast_ratio("#336699", "#336699"), 1.0, places=6)

    def test_ratio_is_never_below_one(self):
        self.assertGreaterEqual(contrast_ratio("#010101", "#020202"), 1.0)


class CheckPairTests(unittest.TestCase):
    def test_high_contrast_pair_passes_normal_text_threshold(self):
        result = check_pair("#000000", "#ffffff")
        self.assertEqual(result["ratio"], 21.0)
        self.assertEqual(result["threshold"], 4.5)
        self.assertTrue(result["passes"])

    def test_low_contrast_pair_fails_normal_text_threshold(self):
        # Two similar mid-grays: well under the 4.5 AA-normal threshold.
        result = check_pair("#888888", "#999999")
        self.assertLess(result["ratio"], 4.5)
        self.assertFalse(result["passes"])

    def test_large_text_uses_the_lower_threshold(self):
        result = check_pair("#767676", "#ffffff", large_text=True)
        self.assertEqual(result["threshold"], 3.0)

    def test_ratio_passing_exactly_at_threshold_counts_as_passing(self):
        # passes is defined as ratio >= threshold, not strictly greater.
        result = check_pair("#000000", "#ffffff")
        self.assertGreaterEqual(result["ratio"], result["threshold"])
        self.assertTrue(result["passes"])

    def test_ratio_is_rounded_to_two_decimal_places(self):
        result = check_pair("#123456", "#abcdef")
        ratio_str = str(result["ratio"])
        decimals = ratio_str.split(".")[1] if "." in ratio_str else ""
        self.assertLessEqual(len(decimals), 2)

    def test_invalid_hex_propagates_the_underlying_assertion(self):
        # check_pair does no validation of its own — malformed input surfaces
        # as an AssertionError from relative_luminance, which callers (e.g.
        # cmd_quality.py's _cmd_check_contrast) are responsible for catching.
        with self.assertRaises(AssertionError):
            check_pair("not-a-color", "#ffffff")


class FindPairsInParamsTests(unittest.TestCase):
    def test_finds_default_fg_bg_pair(self):
        params = {"fg": "#000000", "bg": "#ffffff"}
        self.assertEqual(find_pairs_in_params(params), [("#000000", "#ffffff")])

    def test_finds_default_text_surface_pair(self):
        params = {"text": "#111111", "surface": "#eeeeee"}
        self.assertEqual(find_pairs_in_params(params), [("#111111", "#eeeeee")])

    def test_finds_both_default_pairs_when_both_present(self):
        params = {"fg": "#000", "bg": "#fff", "text": "#111", "surface": "#eee"}
        self.assertEqual(find_pairs_in_params(params), [("#000", "#fff"), ("#111", "#eee")])

    def test_missing_one_half_of_a_pair_excludes_it(self):
        params = {"fg": "#000000"}  # no "bg"
        self.assertEqual(find_pairs_in_params(params), [])

    def test_empty_params_returns_empty_list(self):
        self.assertEqual(find_pairs_in_params({}), [])

    def test_custom_pair_names_override_default(self):
        params = {"ink": "#000000", "paper": "#ffffff", "fg": "#111", "bg": "#222"}
        result = find_pairs_in_params(params, pair_names=(("ink", "paper"),))
        self.assertEqual(result, [("#000000", "#ffffff")])

    def test_default_pair_names_constant_is_fg_bg_and_text_surface(self):
        # Pins the documented convention itself, since callers rely on it.
        self.assertEqual(DEFAULT_PAIR_NAMES, (("fg", "bg"), ("text", "surface")))


if __name__ == "__main__":
    unittest.main()

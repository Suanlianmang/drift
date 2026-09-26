"""
tests/test_lint.py — analysis/lint.py: pure checks over HTML/CSS text.

No DB, no file I/O — every check is a plain str -> list[LintIssue] function,
so these are direct unittest.TestCase tests with literal markup fixtures.
"""

import unittest

from drift.analysis.lint import (
    check_banned_phrase,
    check_local_root_tokens,
    check_no_raw_hex,
    check_token_only,
    check_weights,
    run_all,
)


class CheckNoRawHexTests(unittest.TestCase):
    def test_flags_raw_hex_in_inline_style(self):
        issues = check_no_raw_hex('<div style="color:#ff0000"></div>', "a.html")
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].check, "no-raw-hex")
        self.assertEqual(issues[0].file, "a.html")
        self.assertIn("#ff0000", issues[0].message)

    def test_does_not_flag_hex_inside_a_token_declaration(self):
        issues = check_no_raw_hex(":root { --brand: #336699; }", "tokens.html")
        self.assertEqual(issues, [])

    def test_no_hex_present_returns_no_issues(self):
        self.assertEqual(check_no_raw_hex("<p>hello</p>", "a.html"), [])


class CheckLocalRootTokensTests(unittest.TestCase):
    def test_flags_one_issue_per_root_scoped_custom_property(self):
        text = "<style>:root { --a: 1; --b: 2; }</style>"
        issues = check_local_root_tokens(text, "a.html")
        self.assertEqual({i.check for i in issues}, {"local-root-token"})
        self.assertEqual(len(issues), 2)

    def test_multiple_root_blocks_each_contribute_issues(self):
        text = "<style>:root{--a:1;}</style><style>:root{--b:2;}</style>"
        issues = check_local_root_tokens(text, "a.html")
        self.assertEqual(len(issues), 2)

    def test_no_root_block_means_no_issues(self):
        text = "<style>.foo { color: red; }</style>"
        self.assertEqual(check_local_root_tokens(text, "a.html"), [])

    def test_case_insensitive_root_selector_is_flagged(self):
        text = "<style>:ROOT { --shouty: 1; }</style>"
        issues = check_local_root_tokens(text, "a.html")
        self.assertEqual(len(issues), 1)

    def test_custom_property_outside_root_is_not_flagged(self):
        text = "<style>.card { --scoped: 1; }</style>"
        self.assertEqual(check_local_root_tokens(text, "a.html"), [])

    def test_message_names_the_offending_property_and_the_fix(self):
        text = "<style>:root { --theme-color: red; }</style>"
        issues = check_local_root_tokens(text, "a.html")
        self.assertIn("--theme-color", issues[0].message)
        self.assertIn("elements approve --scope role|global", issues[0].message)


class CheckWeightsTests(unittest.TestCase):
    def test_two_distinct_weights_is_within_default_limit(self):
        text = "font-weight: 400; font-weight: bold;"
        self.assertEqual(check_weights(text, "a.html"), [])

    def test_three_distinct_weights_exceeds_default_limit_of_two(self):
        text = "font-weight: 400; font-weight: 500; font-weight: 700;"
        issues = check_weights(text, "a.html")
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].check, "weights")
        self.assertIn("3 distinct font-weight values", issues[0].message)

    def test_repeated_identical_weight_counts_once(self):
        # Same value repeated many times must not double-count as distinct.
        text = "font-weight: 400;" * 5
        self.assertEqual(check_weights(text, "a.html"), [])

    def test_custom_max_weights_threshold(self):
        text = "font-weight: 400; font-weight: 500;"
        issues = check_weights(text, "a.html", max_weights=1)
        self.assertEqual(len(issues), 1)

    def test_weight_matching_is_case_insensitive(self):
        # "BOLD" and "bold" must be treated as the same weight, not two.
        text = "font-weight: BOLD; font-weight: bold; font-weight: 400; font-weight: 500;"
        issues = check_weights(text, "a.html")
        # {"bold", "400", "500"} -> 3 distinct, over default max of 2.
        self.assertEqual(len(issues), 1)
        self.assertIn("3 distinct", issues[0].message)


class CheckBannedPhraseTests(unittest.TestCase):
    def test_flags_each_default_banned_phrase_present(self):
        text = "Lorem ipsum dolor. TODO: fix this. Click here to continue."
        issues = check_banned_phrase(text, "a.html")
        flagged = {i.message for i in issues}
        self.assertEqual(len(issues), 3)
        self.assertTrue(any("lorem ipsum" in m for m in flagged))
        self.assertTrue(any("todo" in m for m in flagged))
        self.assertTrue(any("click here" in m for m in flagged))

    def test_matching_is_case_insensitive(self):
        issues = check_banned_phrase("FIXME later", "a.html")
        self.assertEqual(len(issues), 1)

    def test_no_banned_phrase_present_returns_no_issues(self):
        self.assertEqual(check_banned_phrase("Welcome to the dashboard.", "a.html"), [])

    def test_custom_phrase_list_overrides_default(self):
        issues = check_banned_phrase("TODO later", "a.html", phrases=("banana",))
        self.assertEqual(issues, [])
        issues = check_banned_phrase("a banana here", "a.html", phrases=("banana",))
        self.assertEqual(len(issues), 1)


class CheckTokenOnlyTests(unittest.TestCase):
    def test_flags_raw_pixel_literal(self):
        issues = check_token_only("margin: 16px;", "a.html")
        self.assertEqual(len(issues), 1)
        self.assertIn("16px", issues[0].message)

    def test_no_raw_pixels_returns_no_issues(self):
        self.assertEqual(check_token_only("margin: var(--space-4);", "a.html"), [])

    def test_flags_multiple_occurrences_independently(self):
        issues = check_token_only("margin: 4px 8px 12px;", "a.html")
        self.assertEqual(len(issues), 3)

    def test_custom_pattern_override(self):
        issues = check_token_only("width: 100%;", "a.html", raw_px_pattern=r"\d+%")
        self.assertEqual(len(issues), 1)


class RunAllTests(unittest.TestCase):
    def test_combines_issues_from_every_included_check(self):
        text = (
            '<style>:root { --local: #ff0000; }</style>'
            '<div style="color:#00ff00">TODO fix</div>'
            "<style>font-weight:100;font-weight:200;font-weight:300;</style>"
        )
        issues = run_all(text, "a.html")
        checks_seen = {i.check for i in issues}
        self.assertIn("no-raw-hex", checks_seen)
        self.assertIn("local-root-token", checks_seen)
        self.assertIn("banned-phrase", checks_seen)
        self.assertIn("weights", checks_seen)

    def test_token_only_check_is_intentionally_excluded_from_run_all(self):
        # run_all's own docstring explains why check_token_only isn't wired
        # in here; this test pins that decision so a future edit that
        # "helpfully" adds it back doesn't slip through unnoticed.
        text = "margin: 16px;"
        issues = run_all(text, "a.html")
        self.assertEqual([i for i in issues if i.check == "token-only"], [])

    def test_clean_document_produces_no_issues(self):
        text = "<style>.card { color: var(--fg); }</style><p>Welcome.</p>"
        self.assertEqual(run_all(text, "a.html"), [])

    def test_every_issue_carries_the_file_name_through(self):
        issues = run_all("TODO", "specific-file.html")
        self.assertTrue(all(i.file == "specific-file.html" for i in issues))


if __name__ == "__main__":
    unittest.main()

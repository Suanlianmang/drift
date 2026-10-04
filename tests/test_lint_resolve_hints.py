"""
tests/test_lint_resolve_hints.py — commit f6b6ec7's key-aware lint messages:
drift/analysis/lint.py's check_var_fallback / check_unregistered_param now
name the governing data-drift key(s) a var() use resolves against (via
var_scope.py) instead of a literal "<role/variant>" placeholder.

tests/test_lint.py already covers the pre-existing message shape/plumbing
(this file does not duplicate those); this file covers the NEW _hint()/
_hint_tail() branches: keys-known, untagged-only ("tag first"), unknown
with capped candidates, unknown with zero candidates, and var-fallback's
"already defined" resolved branch. Pure, no file or DB I/O — params_by_key
is passed in directly as a plain dict.
"""

import unittest

from drift.analysis.lint import check_unregistered_param, check_var_fallback


class UnregisteredParamKeysKnownTests(unittest.TestCase):
    """Variant 1: the selector maps to a real data-drift element — message
    names it and the exact fix commands against THAT key, not a placeholder."""

    def test_message_names_the_governing_key_and_the_real_set_command(self):
        text = '<button data-drift="button/nav" class="nav-btn"></button><style>.nav-btn{color:var(--fg)}</style>'
        issues = check_unregistered_param(text, "f.html", set())
        self.assertEqual(len(issues), 1)
        message = issues[0].message
        self.assertIn("no drift param defines 'fg' for this file.", message)
        self.assertIn("Set it on button/nav (governs `.nav-btn`):", message)
        self.assertIn("drift elements set --key button/nav --param fg --value", message)
        self.assertIn("drift elements approve --key button/nav --param fg --scope role|global", message)
        self.assertIn("Layout values don't belong in var() — hardcode them.", message)

    def test_multiple_governing_keys_are_all_listed(self):
        text = (
            '<div data-drift="a/b" class="x"></div>'
            '<div data-drift="c/d" class="x"></div>'
            "<style>.x{color:var(--fg)}</style>"
        )
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("Set it on a/b, c/d (governs `.x`):", message)
        # The fix command targets the FIRST governing key.
        self.assertIn("drift elements set --key a/b --param fg --value", message)

    def test_also_untagged_suffix_appears_when_some_targets_have_no_key(self):
        # One target resolves to a key, another (same bare name, same
        # selector matching two classes of elements) is untagged.
        text = (
            '<div data-drift="a/b" class="x"></div>'
            '<div class="x" id="plain"></div>'
            "<style>.x{color:var(--fg)}</style>"
        )
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("Set it on a/b", message)
        self.assertIn("Also untagged:", message)
        self.assertIn("div#plain.x", message)


class UnregisteredParamUntaggedOnlyTests(unittest.TestCase):
    """Variant 2: the selector maps to a real element, but neither it nor
    any ancestor is tagged — "tag it first", no placeholder key."""

    def test_tag_first_message_names_the_selector_and_element(self):
        text = '<div class="x"></div><style>.x{color:var(--fg)}</style>'
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("`.x` (div.x) has no data-drift ancestor, so no drift param reaches it.", message)
        self.assertIn('Tag it or an ancestor first (data-drift="role/variant")', message)
        self.assertIn("drift elements set --key <role/variant> --param fg --value", message)
        self.assertIn("drift elements approve --key <role/variant> --param fg --scope role|global", message)
        # No "no drift param defines" lead-in for the untagged-only branch.
        self.assertNotIn("no drift param defines", message)


class UnregisteredParamUnknownCandidatesTests(unittest.TestCase):
    """Variant 3: the selector can't be mapped to markup at all (script-built,
    JS-added class, or unsupported grammar) — list the file's OTHER known
    keys as candidates, capped at 6 with a "+N" suffix beyond that."""

    def test_unsupported_selector_lists_the_files_other_keys_as_candidates(self):
        text = '<div data-drift="role/variant"></div><div class="x"></div><style>.x:has(.y){color:var(--fg)}</style>'
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("`.x:has(.y)` couldn't be mapped to markup", message)
        self.assertIn("one of: role/variant:", message)
        self.assertIn("drift elements set --key <role/variant> --param fg --value", message)

    def test_candidate_list_is_capped_at_six_with_a_remainder_count(self):
        tags = "".join(f'<div data-drift="k{i}/v"></div>' for i in range(8))
        text = tags + '<div class="x"></div><style>.x:has(.y){color:var(--fg)}</style>'
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("one of: k0/v, k1/v, k2/v, k3/v, k4/v, k5/v (+2):", message)

    def test_fewer_than_six_candidates_has_no_remainder_suffix(self):
        text = (
            '<div data-drift="k0/v"></div><div data-drift="k1/v"></div>'
            '<div class="x"></div><style>.x:has(.y){color:var(--fg)}</style>'
        )
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("one of: k0/v, k1/v:", message)
        self.assertNotIn("+", message)


class UnregisteredParamZeroCandidatesTests(unittest.TestCase):
    """Variant 4: nothing can be mapped AND the file has zero data-drift
    elements anywhere — falls back to the untagged-style "tag it" message,
    but says the file has none at all."""

    def test_no_data_drift_element_in_the_whole_file(self):
        text = '<div class="x"></div><style>.x:has(.y){color:var(--fg)}</style>'
        issues = check_unregistered_param(text, "f.html", set())
        message = issues[0].message
        self.assertIn("this file has no data-drift element.", message)
        self.assertIn('Tag it or an ancestor first (data-drift="role/variant")', message)


class VarFallbackResolvedTests(unittest.TestCase):
    """var-fallback: when params_by_key is supplied and the use actually
    resolves, the message says WHERE it's already defined instead of
    telling the user to register it (which would be redundant/wrong)."""

    def test_resolved_fallback_names_the_key_and_value_instead_of_asking_to_register(self):
        text = '<button data-drift="button/nav" class="nav-btn"></button><style>.nav-btn{color:var(--fg, blue)}</style>'
        params_by_key = {"button/nav": {"fg": ("red", "param")}}
        issues = check_var_fallback(text, "f.html", params_by_key)
        self.assertEqual(len(issues), 1)
        message = issues[0].message
        self.assertEqual(
            message,
            "L1 var(--fg, blue) — fallback hides a missing drift param. "
            "Already defined via button/nav (red) — delete the fallback.",
        )
        self.assertNotIn("Remove the fallback and register", message)

    def test_unresolved_fallback_still_uses_the_register_wording_with_a_key_hint(self):
        text = '<button data-drift="button/nav" class="nav-btn"></button><style>.nav-btn{color:var(--fg, blue)}</style>'
        issues = check_var_fallback(text, "f.html", params_by_key={"button/nav": {}})
        message = issues[0].message
        self.assertIn("Remove the fallback and register the value:", message)
        self.assertIn("Set it on button/nav (governs `.nav-btn`):", message)

    def test_no_params_by_key_supplied_falls_back_to_pre_existing_behavior(self):
        # Backward-compatible call shape (positional text, file only) must
        # still work exactly as it did before params_by_key existed.
        text = "<style>a{color:var(--x, red);}</style>"
        issues = check_var_fallback(text, "f.html")
        self.assertEqual(len(issues), 1)
        self.assertIn("Remove the fallback and register the value:", issues[0].message)

    def test_multiple_distinct_resolutions_are_both_named(self):
        # Two targets of the same use resolve to DIFFERENT (key, value)
        # pairs — both must be named in the "Already defined via" clause.
        text = (
            '<div data-drift="a/b" class="x"></div>'
            '<div data-drift="c/d" class="x"></div>'
            "<style>.x{color:var(--fg, blue)}</style>"
        )
        params_by_key = {"a/b": {"fg": ("red", "param")}, "c/d": {"fg": ("green", "param")}}
        issues = check_var_fallback(text, "f.html", params_by_key)
        message = issues[0].message
        self.assertIn("Already defined via a/b (red), c/d (green)", message)


if __name__ == "__main__":
    unittest.main()

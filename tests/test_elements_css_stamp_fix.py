"""
tests/test_elements_css_stamp_fix.py — regression coverage for batch 2's
cache-stamp fix in drift/server/api.py (_elements_css_stamp).

The old stamp was MAX(updated_at) across elements/element_params/
param_prefs. Per the plan's "Findings" section, that missed two real cases:
  1. A DELETE (elements unset/unapprove) drops a row without bumping any
     updated_at a MAX() would see -> the cache kept serving stale CSS.
  2. Two different-value writes landing in the same wall-clock second
     (updated_at is second-precision) -> MAX() doesn't change either.
The new stamp is a content fingerprint (row counts + concatenated row
values) that must catch both. These tests patch drift.clock.now to a
constant so "same second" isn't a timing race — it's the actual scenario
under test.

tests/test_api_elements_css.py already covers the cache's general hit/miss
mechanics (pre-existing, still valid); this file is specifically the four
previously-broken scenarios plus the empty-DB boundary.
"""

import unittest
from unittest.mock import patch

from drift.db import elements as elements_db
from drift.db import prefs as prefs_db
from drift.db.prefs import GLOBAL_SCOPE_KEY
from drift.server import api

from tests.testutil import DriftDBTestCase


def _reset_css_cache() -> None:
    api._elements_css_cache.clear()


def _css_cache() -> dict:
    """The cache entry generate_elements_css uses for the current project DB
    (the cache is keyed per resolved db_path — see api._cache_key)."""
    return api._elements_css_cache.setdefault(api._cache_key(None), {"stamp": "", "css": ""})


class ElementsCssStampFixTests(DriftDBTestCase):
    def setUp(self):
        super().setUp()
        _reset_css_cache()

    def test_stamp_reflects_an_unset(self):
        element = elements_db.create_element("badge", "stamp-unset")
        elements_db.set_param(element["id"], "bg", "red", source="set")

        first_css = api.generate_elements_css(use_cache=True)
        self.assertIn("--bg: red;", first_css)

        elements_db.unset_param(element["id"], "bg")
        second_css = api.generate_elements_css(use_cache=True)

        # Old MAX(updated_at) stamp: unset_param deletes the element_params
        # row (no updated_at left to contribute a MAX from) but does bump
        # elements.updated_at too, so this specific case might have
        # accidentally worked under the old stamp as well — the assertion
        # that matters is the actual observable behavior: cache must not
        # serve the stale block after the param is gone.
        self.assertNotIn("--bg: red;", second_css)
        self.assertNotIn("badge/stamp-unset", second_css)

    def test_stamp_reflects_an_unapprove(self):
        # Unapprove deletes a param_prefs row with NO corresponding
        # elements/element_params write at all -> nothing bumps any
        # updated_at the old MAX() query would see. This is the clean,
        # unambiguous regression case for finding #1.
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "shadow", "0 1px 2px")
        element = elements_db.create_element("card", "stamp-unapprove")
        # No live param of its own -> picks up the global pref in the CSS.

        first_css = api.generate_elements_css(use_cache=True)
        self.assertIn("--shadow: 0 1px 2px;", first_css)

        prefs_db.delete_pref("global", GLOBAL_SCOPE_KEY, "shadow")
        second_css = api.generate_elements_css(use_cache=True)

        self.assertNotIn("--shadow", second_css)
        self.assertNotIn("card/stamp-unapprove", second_css)

    def test_stamp_reflects_a_same_second_value_change(self):
        # Two different set_param calls pinned to the exact same clock.now()
        # value. Under the old MAX(updated_at) stamp these are
        # indistinguishable -> stale cache. The new fingerprint includes the
        # param's own value in the concatenation, so it must change even
        # though every updated_at involved is identical.
        with patch("drift.db.elements.clock.now", return_value="2026-01-01T00:00:00+00:00"):
            element = elements_db.create_element("tag", "stamp-same-second")
            elements_db.set_param(element["id"], "bg", "blue", source="set")

            first_css = api.generate_elements_css(use_cache=True)
            self.assertIn("--bg: blue;", first_css)

            elements_db.set_param(element["id"], "bg", "green", source="set")
            second_css = api.generate_elements_css(use_cache=True)

        self.assertIn("--bg: green;", second_css)
        self.assertNotIn("--bg: blue;", second_css)

    def test_stamp_reflects_delete_and_reinsert_of_the_same_value_in_the_same_second(self):
        # The hardest case: param_prefs row for (scope, scope_key, param) is
        # deleted and then re-inserted with the EXACT SAME value, all within
        # the same pinned second. The row's `id` changes (fresh
        # AUTOINCREMENT) even though every other column is identical -- the
        # fingerprint includes `id` in its concatenation specifically so
        # this round-trip is still detected as a change.
        element = elements_db.create_element("tag", "stamp-reinsert")
        elements_db.set_param(element["id"], "fg", "white", source="set")

        with patch("drift.clock.now", return_value="2026-01-01T00:00:00+00:00"):
            prefs_db.approve_element(element["key"], "fg", scope="global")
            first_css = api.generate_elements_css(use_cache=True)
            first_stamp = _css_cache()["stamp"]

            prefs_db.delete_pref("global", GLOBAL_SCOPE_KEY, "fg")
            prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "fg", "white")  # same value, new row id
            second_css = api.generate_elements_css(use_cache=True)
            second_stamp = _css_cache()["stamp"]

        # Content is unchanged (live param "white" always wins anyway), but
        # the stamp itself must have moved -- proving a genuine recompute
        # happened rather than a lucky cache hit on unchanged content.
        self.assertIn("--fg: white;", first_css)
        self.assertIn("--fg: white;", second_css)
        self.assertNotEqual(first_stamp, second_stamp)

    def test_empty_database_stamp_is_non_empty_but_css_is_empty_string(self):
        # generate_elements_css's cache-hit check is `if use_cache and stamp
        # and stamp == cache["stamp"]` -- an empty-string stamp would be
        # falsy and defeat caching entirely for a brand-new project. The new
        # fingerprint's first segment is always "0:0" on an empty elements
        # table, which is non-empty even though no element exists yet.
        stamp = api._elements_css_stamp()
        self.assertNotEqual(stamp, "")
        css = api.generate_elements_css(use_cache=True)
        self.assertEqual(css, "")


if __name__ == "__main__":
    unittest.main()

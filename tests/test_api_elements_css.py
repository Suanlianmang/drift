"""
tests/test_api_elements_css.py — coverage for drift/server/api.py's
generate_elements_css and its supporting cache.

generate_elements_css is the heart of drift's "approve once, propagate
everywhere" cascade: it merges each element's live params (element_params)
over its resolved role/global preferred defaults (param_prefs), with live
values winning on conflict. These tests lock in that merge order plus the
edge cases (no params at all, cache staleness) explicitly called out in the
module's docstring and inline comments.
"""

import json
import unittest
from unittest.mock import patch

from drift.db import elements as elements_db
from drift.db import prefs as prefs_db
from drift.server import api

from tests.testutil import DriftDBTestCase


def _reset_css_cache() -> None:
    """Reset the module-level elements.css cache to its just-imported state.

    The cache is a plain module dict, not reset between tests automatically.
    Tests that exercise the cache mechanism itself must start from a known
    state, otherwise a stamp collision with whatever a previous test left
    behind (same-second timestamps are entirely possible — clock.now() is
    second-precision) would make assertions flaky/order-dependent.
    """
    api._elements_css_cache.clear()


def _css_cache() -> dict:
    """The cache entry generate_elements_css uses for the current project DB
    (the cache is keyed per resolved db_path — see api._cache_key)."""
    return api._elements_css_cache.setdefault(api._cache_key(None), {"stamp": "", "css": ""})


class GenerateElementsCssMergeTests(DriftDBTestCase):
    """Merge/precedence behavior. use_cache=False throughout: these tests care
    about *what* gets generated, not the caching layer, so they must not be
    coupled to wall-clock timestamp resolution (see cache tests below for that)."""

    def test_element_with_no_params_and_no_pref_gets_no_block(self):
        # Element has zero live params and nothing approved at its role or
        # globally -> merged dict is empty -> generate_elements_css must skip
        # it entirely (the `if not merged: continue` branch).
        elements_db.create_element("widget", "bare")
        css = api.generate_elements_css(use_cache=False)
        self.assertNotIn("widget/bare", css)
        self.assertEqual(css, "")

    def test_element_with_live_param_and_no_pref_gets_a_block(self):
        element = elements_db.create_element("badge", "solid")
        elements_db.set_param(element["id"], "color", "red", source="set")
        css = api.generate_elements_css(use_cache=False)
        self.assertIn('[data-drift="badge/solid"] {', css)
        self.assertIn("  --color: red;", css)

    def test_role_scope_pref_propagates_to_sibling_with_no_own_param(self):
        # Approve a param at role scope using one element's current value,
        # then confirm a *different* element sharing that role — with no
        # live params of its own — still gets a block carrying the role pref.
        source = elements_db.create_element("button", "primary")
        elements_db.set_param(source["id"], "radius", "4px", source="set")
        prefs_db.approve_element(source["key"], "radius", scope="role")

        sibling = elements_db.create_element("button", "secondary")
        css = api.generate_elements_css(use_cache=False)

        self.assertIn('[data-drift="button/secondary"] {\n  --radius: 4px;\n}', css)
        self.assertIn(sibling["key"], css)

    def test_global_scope_pref_applies_regardless_of_role(self):
        # Global scope is not filtered by role at all (db/prefs.py's
        # resolve_all always unions scope='global' rows) — an element whose
        # role never approved anything still inherits the global default.
        source = elements_db.create_element("input", "text")
        elements_db.set_param(source["id"], "font-size", "12px", source="set")
        prefs_db.approve_element(source["key"], "font-size", scope="global")

        unrelated = elements_db.create_element("totally", "unrelated")
        css = api.generate_elements_css(use_cache=False)

        self.assertIn('[data-drift="totally/unrelated"] {\n  --font-size: 12px;\n}', css)

    def test_live_param_wins_over_conflicting_role_pref(self):
        # The core cascade guarantee: an element that has explicitly
        # overridden a param locally must not be clobbered by a role/global
        # default for the same param name, even after that default is
        # approved from a *different* element's value.
        role_source = elements_db.create_element("card", "reference")
        elements_db.set_param(role_source["id"], "padding", "8px", source="set")
        prefs_db.approve_element(role_source["key"], "padding", scope="role")

        overridden = elements_db.create_element("card", "compact")
        elements_db.set_param(overridden["id"], "padding", "2px", source="set")

        css = api.generate_elements_css(use_cache=False)
        # Exact block match: if the role pref (8px) had leaked in instead of
        # or alongside the live value, this block would read differently.
        self.assertIn('[data-drift="card/compact"] {\n  --padding: 2px;\n}', css)

    def test_element_scope_pref_outranks_role_and_global(self):
        # resolve_all's precedence is element -> role -> global. Write the
        # *same param name* as a preference at all three scopes with three
        # different values, for an element that has NO live param of its
        # own — isolating resolve_all's scope-ordering from the separate
        # "live value always wins over any pref" rule tested above.
        #
        # approve_element() requires the element to already carry the
        # current value it's approving, which would force the live param to
        # exist too — so this goes through prefs_db.upsert_pref() directly,
        # the same write approve_element makes internally, to keep the two
        # concerns isolated.
        target = elements_db.create_element("tag", "info")
        prefs_db.upsert_pref("global", prefs_db.GLOBAL_SCOPE_KEY, "bg", "global-value")
        prefs_db.upsert_pref("role", target["role"], "bg", "role-value")
        prefs_db.upsert_pref("element", target["key"], "bg", "element-value")

        css = api.generate_elements_css(use_cache=False)
        self.assertIn('[data-drift="tag/info"] {\n  --bg: element-value;\n}', css)

    def test_multiple_elements_each_get_their_own_block(self):
        a = elements_db.create_element("a", "one")
        elements_db.set_param(a["id"], "x", "1", source="set")
        b = elements_db.create_element("b", "two")
        elements_db.set_param(b["id"], "y", "2", source="set")

        css = api.generate_elements_css(use_cache=False)
        self.assertIn('[data-drift="a/one"]', css)
        self.assertIn('[data-drift="b/two"]', css)
        # Two blocks joined by a blank line, per generate_elements_css's
        # "\n\n".join(blocks) — verifies the separator, not just presence.
        self.assertEqual(css.count("\n\n"), 1)

    def test_empty_database_produces_empty_stylesheet(self):
        # No elements at all (boundary: n=0) -> no blocks -> "" exactly, not
        # a stray newline (generate_elements_css only appends "\n" when
        # `blocks` is non-empty).
        css = api.generate_elements_css(use_cache=False)
        self.assertEqual(css, "")

    def test_falsy_but_nonempty_param_value_is_not_dropped(self):
        # "0" is falsy in a boolean sense but a perfectly valid CSS custom
        # property value; the merge only skips when the whole `merged` dict
        # is empty, never based on an individual value's truthiness.
        element = elements_db.create_element("counter", "zero")
        elements_db.set_param(element["id"], "count", "0", source="set")
        css = api.generate_elements_css(use_cache=False)
        self.assertIn("--count: 0;", css)


class GenerateElementsCssViaApiHandleTests(DriftDBTestCase):
    """Drive the same cascade through the pure api.handle() dispatcher instead
    of calling drift.db.* directly, per the coverage brief.

    Note: GET /drift/elements.css itself is served by drift/server/app.py's
    socket layer directly (`api.generate_elements_css()`), not by a route in
    api.handle()'s table — handle() only knows /api/* paths. So this test
    exercises the create/patch/approve endpoints that *feed* the stylesheet
    through handle(), then calls generate_elements_css() directly to observe
    the result, which is the closest equivalent reachable without a socket.
    """

    def setUp(self) -> None:
        super().setUp()
        _reset_css_cache()

    def test_create_patch_and_approve_flow_reflected_in_stylesheet(self):
        status, _, body = api.handle("POST", "/api/elements", {}, b'{"role": "chip", "variant": "info"}')
        self.assertEqual(status, 201)
        element = json.loads(body)

        status, _, body = api.handle(
            "PATCH", f"/api/elements/{element['id']}/params", {}, b'{"bg": "#eee"}'
        )
        self.assertEqual(status, 200)

        status, _, body = api.handle(
            "POST", f"/api/elements/{element['id']}/approve", {}, b'{"scope": "role", "param": "bg"}'
        )
        self.assertEqual(status, 200)

        # A sibling in the same role, created purely through handle(), with
        # no params of its own — should inherit "bg" from the role approval.
        status, _, body = api.handle("POST", "/api/elements", {}, b'{"role": "chip", "variant": "warning"}')
        self.assertEqual(status, 201)

        css = api.generate_elements_css(use_cache=False)
        self.assertIn('[data-drift="chip/info"] {\n  --bg: #eee;\n}', css)
        self.assertIn('[data-drift="chip/warning"] {\n  --bg: #eee;\n}', css)

    def test_approve_unknown_element_via_handle_returns_404(self):
        status, _, body = api.handle(
            "POST", "/api/elements/999999/approve", {}, b'{"scope": "global"}'
        )
        self.assertEqual(status, 404)

    def test_patch_params_with_empty_body_returns_400(self):
        status, _, body = api.handle("POST", "/api/elements", {}, b'{"role": "x", "variant": "y"}')
        element = json.loads(body)
        status, _, body = api.handle("PATCH", f"/api/elements/{element['id']}/params", {}, b"{}")
        self.assertEqual(status, 400)


class EscapeCssSelectorTests(unittest.TestCase):
    """_escape_css_selector is drift's only defense-in-depth boundary against
    a crafted key breaking out of the `[data-drift="..."]` string literal.

    db/elements.py's _make_key already restricts role/variant to a safe
    charset before a key can exist at all, so in practice this function is
    never exercised with hostile input — but the module's own docstring says
    generation "must not rely on that invariant blindly", so this is tested
    directly and independently of that upstream guarantee.
    """

    def test_backslash_is_escaped(self):
        self.assertEqual(api._escape_css_selector("a\\b"), "a\\\\b")

    def test_double_quote_is_escaped(self):
        self.assertEqual(api._escape_css_selector('a"b'), 'a\\"b')

    def test_newline_and_carriage_return_are_stripped(self):
        self.assertEqual(api._escape_css_selector("a\nb\rc"), "abc")

    def test_combined_attack_string(self):
        # "] { background: url(evil) } [data-drift=" style breakout attempt.
        hostile = '"}\nbody{background:red}[x="'
        escaped = api._escape_css_selector(hostile)
        self.assertNotIn("\n", escaped)
        self.assertEqual(escaped, '\\"}body{background:red}[x=\\"')

    def test_plain_value_is_unchanged(self):
        self.assertEqual(api._escape_css_selector("button/primary"), "button/primary")

    def test_empty_string_is_unchanged(self):
        self.assertEqual(api._escape_css_selector(""), "")


class ElementsCssCacheTests(DriftDBTestCase):
    """The stamp-based cache: a content fingerprint of elements/element_params/
    param_prefs (see api._elements_css_stamp), recomputed per call. These tests patch drift.clock.now
    directly rather than sleeping, so the suite stays fast and deterministic
    regardless of the real clock's second-level resolution.
    """

    def setUp(self) -> None:
        super().setUp()
        _reset_css_cache()

    def test_cache_hit_returns_cached_css_without_recomputing(self):
        element = elements_db.create_element("cached", "one")
        elements_db.set_param(element["id"], "x", "1", source="set")

        api.generate_elements_css(use_cache=True)  # populate the cache
        stamp = _css_cache()["stamp"]
        self.assertNotEqual(stamp, "", "stamp must be non-empty once a param exists")

        # Poke a sentinel into the cache under the *same* stamp. If
        # generate_elements_css actually recomputed instead of trusting the
        # cache, this sentinel would never come back.
        _css_cache()["css"] = "/* sentinel */"
        result = api.generate_elements_css(use_cache=True)
        self.assertEqual(result, "/* sentinel */")

    def test_cache_invalidates_when_a_pref_is_approved(self):
        with patch("drift.clock.now", return_value="2026-01-01T00:00:00+00:00"):
            element = elements_db.create_element("cached", "two")
            elements_db.set_param(element["id"], "x", "1", source="set")

        first = api.generate_elements_css(use_cache=True)
        self.assertIn("--x: 1;", first)
        stamp_after_first = _css_cache()["stamp"]

        # Approving writes a new param_prefs row — the stamp's fingerprint
        # must pick this up even though the
        # underlying element_params row for "x" didn't itself change.
        with patch("drift.clock.now", return_value="2026-01-01T00:00:05+00:00"):
            prefs_db.approve_element(element["key"], "x", scope="global")

        second = api.generate_elements_css(use_cache=True)
        stamp_after_second = _css_cache()["stamp"]

        self.assertNotEqual(
            stamp_after_first, stamp_after_second,
            "approving a pref must change the cache stamp (new param_prefs row)",
        )
        # Content is unchanged (live param still wins), but it must have been
        # a genuine recompute, not a stale cache hit — proven by the stamp
        # having moved forward above.
        self.assertIn("--x: 1;", second)

    def test_use_cache_false_bypasses_and_does_not_pollute_cache(self):
        element = elements_db.create_element("cached", "three")
        elements_db.set_param(element["id"], "x", "1", source="set")

        # Seed the cache with a stamp that matches the current DB state and
        # an obviously-wrong sentinel css.
        api.generate_elements_css(use_cache=True)
        _css_cache()["css"] = "/* stale sentinel */"
        seeded_stamp = _css_cache()["stamp"]

        result = api.generate_elements_css(use_cache=False)
        self.assertIn("--x: 1;", result)
        self.assertNotEqual(result, "/* stale sentinel */")

        # use_cache=False must not have overwritten the cache dict either —
        # generate_elements_css only writes the cache inside `if use_cache`.
        self.assertEqual(_css_cache()["css"], "/* stale sentinel */")
        self.assertEqual(_css_cache()["stamp"], seeded_stamp)


if __name__ == "__main__":
    unittest.main()

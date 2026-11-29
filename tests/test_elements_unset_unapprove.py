"""
tests/test_elements_unset_unapprove.py — coverage for batch 2 item 6:
`elements unset` / `elements unapprove`, their supporting db functions
(drift/db/elements.py's unset_param, drift/db/prefs.py's scope_key_for and
delete_pref), and prefs.approve_element's refactor onto scope_key_for.

DB layer (direct calls, no CLI) and CLI layer (dispatch_elements) are both
covered — the CLI layer adds the "still resolves via pref" / "came from a
scan" note logic and the user-facing error text, which the DB functions
know nothing about.
"""

import argparse
import unittest
from unittest.mock import patch

from drift.cli.cmd_elements import dispatch_elements
from drift.db import elements as elements_db
from drift.db import prefs as prefs_db
from drift.db.prefs import GLOBAL_SCOPE_KEY

from tests.testutil import DriftDBTestCase


def _unset_args(key: str, param: str) -> argparse.Namespace:
    return argparse.Namespace(command="unset", key=key, param=param)


def _unapprove_args(param: str, scope: str, key=None) -> argparse.Namespace:
    return argparse.Namespace(command="unapprove", param=param, scope=scope, key=key)


# ---------------------------------------------------------------------------
# db/elements.py: unset_param
# ---------------------------------------------------------------------------

class UnsetParamDbTests(DriftDBTestCase):
    def test_removes_and_returns_the_row(self):
        element = elements_db.create_element("button", "primary")
        elements_db.set_param(element["id"], "radius", "8px", source="set")

        removed = elements_db.unset_param(element["id"], "radius")

        self.assertEqual(removed["name"], "radius")
        self.assertEqual(removed["value"], "8px")
        self.assertEqual(removed["source"], "set")
        # The param is actually gone from the live row, not just reported
        # as removed.
        refreshed = elements_db.get_element_by_id(element["id"])
        self.assertNotIn("radius", refreshed["params"])

    def test_absent_param_returns_none(self):
        element = elements_db.create_element("button", "ghost")
        result = elements_db.unset_param(element["id"], "never-set")
        self.assertIsNone(result)

    def test_missing_element_raises_value_error(self):
        with self.assertRaises(ValueError):
            elements_db.unset_param(999999, "radius")

    def test_updated_at_is_bumped(self):
        # Patch clock.now to hand out two distinct, known timestamps: one at
        # creation, one at unset. If unset_param stopped touching
        # elements.updated_at, the second value would never show up.
        with patch("drift.db.elements.clock.now", return_value="2026-01-01T00:00:00+00:00"):
            element = elements_db.create_element("badge", "solid")
            elements_db.set_param(element["id"], "bg", "red", source="set")
        created_updated_at = elements_db.get_element_by_id(element["id"])["updated_at"]

        with patch("drift.db.elements.clock.now", return_value="2026-01-01T00:00:05+00:00"):
            elements_db.unset_param(element["id"], "bg")
        after_unset_updated_at = elements_db.get_element_by_id(element["id"])["updated_at"]

        self.assertEqual(created_updated_at, "2026-01-01T00:00:00+00:00")
        self.assertEqual(after_unset_updated_at, "2026-01-01T00:00:05+00:00")

    def test_does_not_write_an_element_param_history_row(self):
        # The CHECK(source IN ('set','scan','fork')) constraint has no slot
        # for 'unset' — unset_param's docstring says it deliberately skips
        # writing history. Confirm the history row count set_param created
        # is unchanged after unset_param.
        element = elements_db.create_element("badge", "outline")
        elements_db.set_param(element["id"], "border", "1px", source="set")
        count_before = len(elements_db.param_history(element["id"]))

        elements_db.unset_param(element["id"], "border")
        count_after = len(elements_db.param_history(element["id"]))

        self.assertEqual(count_before, 1)
        self.assertEqual(count_after, 1)


# ---------------------------------------------------------------------------
# db/prefs.py: scope_key_for
# ---------------------------------------------------------------------------

class ScopeKeyForTests(DriftDBTestCase):
    def test_element_scope_returns_the_element_key_itself(self):
        self.assertEqual(prefs_db.scope_key_for("element", "button/primary"), "button/primary")

    def test_role_scope_returns_the_role_part(self):
        self.assertEqual(prefs_db.scope_key_for("role", "button/primary"), "button")

    def test_global_scope_returns_the_fixed_global_key(self):
        self.assertEqual(prefs_db.scope_key_for("global", None), GLOBAL_SCOPE_KEY)

    def test_global_scope_ignores_a_provided_element_key(self):
        # Global scope must not care what element_key is, even a well-formed
        # one — the scope_key is always the fixed constant.
        self.assertEqual(prefs_db.scope_key_for("global", "button/primary"), GLOBAL_SCOPE_KEY)

    def test_element_scope_with_none_key_raises(self):
        with self.assertRaises(ValueError):
            prefs_db.scope_key_for("element", None)

    def test_element_scope_with_empty_key_raises(self):
        with self.assertRaises(ValueError):
            prefs_db.scope_key_for("element", "")

    def test_element_scope_with_no_slash_raises(self):
        with self.assertRaises(ValueError):
            prefs_db.scope_key_for("element", "noslash")

    def test_role_scope_accepts_a_bare_role_with_no_slash(self):
        # drift.md: "--scope role also accepts a bare role for --key (e.g.
        # --key button), not just role/variant".
        self.assertEqual(prefs_db.scope_key_for("role", "button"), "button")

    def test_role_scope_bare_role_is_stripped(self):
        self.assertEqual(prefs_db.scope_key_for("role", "  button  "), "button")

    def test_role_scope_with_empty_key_raises(self):
        with self.assertRaises(ValueError):
            prefs_db.scope_key_for("role", "   ")

    def test_role_scope_with_missing_role_part_raises(self):
        with self.assertRaises(ValueError):
            prefs_db.scope_key_for("role", "/primary")

    def test_role_scope_with_missing_variant_part_raises(self):
        with self.assertRaises(ValueError):
            prefs_db.scope_key_for("role", "button/")


# ---------------------------------------------------------------------------
# db/prefs.py: delete_pref
# ---------------------------------------------------------------------------

class DeletePrefDbTests(DriftDBTestCase):
    def test_removes_the_exact_row_and_returns_it(self):
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "radius", "4px")
        removed = prefs_db.delete_pref("global", GLOBAL_SCOPE_KEY, "radius")
        self.assertEqual(removed["value"], "4px")
        self.assertEqual(prefs_db.list_global_prefs(), [])

    def test_absent_row_returns_none(self):
        result = prefs_db.delete_pref("global", GLOBAL_SCOPE_KEY, "never-approved")
        self.assertIsNone(result)

    def test_only_the_matching_scope_key_is_removed(self):
        # Two role-scope prefs for the same param, different scope_key
        # (role) — deleting one must not touch the other.
        prefs_db.upsert_pref("role", "button", "radius", "4px")
        prefs_db.upsert_pref("role", "icon", "radius", "2px")

        prefs_db.delete_pref("role", "button", "radius")

        self.assertIsNone(prefs_db.resolve_param("button/x", "button", "radius"))
        value, scope = prefs_db.resolve_param("icon/x", "icon", "radius")
        self.assertEqual((value, scope), ("2px", "role"))

    def test_only_the_matching_param_is_removed(self):
        # Same (scope, scope_key), two different params — deleting one must
        # leave the other alone.
        prefs_db.upsert_pref("role", "button", "radius", "4px")
        prefs_db.upsert_pref("role", "button", "shadow", "none")

        prefs_db.delete_pref("role", "button", "radius")

        self.assertIsNone(prefs_db.resolve_param("button/x", "button", "radius"))
        value, scope = prefs_db.resolve_param("button/x", "button", "shadow")
        self.assertEqual((value, scope), ("none", "role"))

    def test_elements_approve_count_is_untouched_by_delete_pref(self):
        # Plan note: "elements.approve_count left untouched" — delete_pref
        # only ever touches param_prefs, never the elements table's own
        # approve_count counter (that counter tracks how many times
        # `approve` was invoked on the element, which is a fact about
        # history, not about what's currently approved).
        element = elements_db.create_element("tag", "count-check")
        elements_db.set_param(element["id"], "bg", "red", source="set")
        prefs_db.approve_element(element["key"], "bg", scope="element")
        approve_count_before = elements_db.get_element_by_id(element["id"])["approve_count"]

        prefs_db.delete_pref("element", element["key"], "bg")
        approve_count_after = elements_db.get_element_by_id(element["id"])["approve_count"]

        self.assertEqual(approve_count_before, 1)
        self.assertEqual(approve_count_after, 1)


# ---------------------------------------------------------------------------
# db/prefs.py: approve_element, unchanged behavior after the scope_key_for
# refactor
# ---------------------------------------------------------------------------

class ApproveElementUnchangedTests(DriftDBTestCase):
    def test_element_scope_approves_using_the_element_key(self):
        element = elements_db.create_element("tag", "info")
        elements_db.set_param(element["id"], "bg", "blue", source="set")
        prefs_db.approve_element(element["key"], "bg", scope="element")
        value, scope = prefs_db.resolve_param(element["key"], element["role"], "bg")
        self.assertEqual((value, scope), ("blue", "element"))

    def test_role_scope_approves_using_the_role(self):
        element = elements_db.create_element("tag", "warn")
        elements_db.set_param(element["id"], "bg", "yellow", source="set")
        prefs_db.approve_element(element["key"], "bg", scope="role")
        value, scope = prefs_db.resolve_param("tag/other", "tag", "bg")
        self.assertEqual((value, scope), ("yellow", "role"))

    def test_global_scope_approves_regardless_of_role(self):
        element = elements_db.create_element("tag", "danger")
        elements_db.set_param(element["id"], "bg", "red", source="set")
        prefs_db.approve_element(element["key"], "bg", scope="global")
        value, scope = prefs_db.resolve_param("anything/x", "anything", "bg")
        self.assertEqual((value, scope), ("red", "global"))

    def test_param_none_approves_every_current_param(self):
        element = elements_db.create_element("tag", "multi")
        elements_db.set_param(element["id"], "bg", "green", source="set")
        elements_db.set_param(element["id"], "fg", "white", source="set")
        results = prefs_db.approve_element(element["key"], None, scope="element")
        approved_params = {r["param"] for r in results}
        self.assertEqual(approved_params, {"bg", "fg"})

    def test_unknown_element_raises_value_error(self):
        with self.assertRaises(ValueError):
            prefs_db.approve_element("nope/nope", "bg", scope="element")

    def test_approving_a_param_with_no_current_value_raises_value_error(self):
        element = elements_db.create_element("tag", "empty")
        with self.assertRaises(ValueError):
            prefs_db.approve_element(element["key"], "never-set", scope="element")


# ---------------------------------------------------------------------------
# CLI: dispatch_elements "unset"
# ---------------------------------------------------------------------------

class CliUnsetTests(DriftDBTestCase):
    def test_unset_text_and_data_shape(self):
        element = elements_db.create_element("button", "primary")
        elements_db.set_param(element["id"], "radius", "8px", source="set")

        result = dispatch_elements(_unset_args("button/primary", "radius"))

        self.assertEqual(result["kind"], "lines")
        self.assertEqual(result["lines"][0], "button/primary: radius unset (was 8px)")
        data = result["data"]
        self.assertEqual(data["key"], "button/primary")
        self.assertEqual(data["param"], "radius")
        self.assertEqual(data["removed"]["value"], "8px")
        self.assertEqual(data["notes"], [])

    def test_unset_element_not_found(self):
        result = dispatch_elements(_unset_args("nope/nope", "radius"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: element 'nope/nope' not found.")

    def test_unset_param_not_on_element_lists_sorted_current_params(self):
        element = elements_db.create_element("button", "primary")
        elements_db.set_param(element["id"], "zeta", "1", source="set")
        elements_db.set_param(element["id"], "alpha", "2", source="set")

        result = dispatch_elements(_unset_args("button/primary", "missing"))

        self.assertEqual(result["kind"], "error")
        self.assertEqual(
            result["text"],
            "Error: button/primary has no param 'missing' (current: alpha, zeta).",
        )

    def test_unset_param_not_on_element_with_no_params_shows_none(self):
        elements_db.create_element("button", "bare")
        result = dispatch_elements(_unset_args("button/bare", "missing"))
        self.assertEqual(
            result["text"],
            "Error: button/bare has no param 'missing' (current: (none)).",
        )

    def test_unset_scan_sourced_param_adds_the_scan_note(self):
        element = elements_db.get_or_create_element("card", "surface", origin="scanned")
        elements_db.set_param(element["id"], "padding", "4px", source="scan")

        result = dispatch_elements(_unset_args("card/surface", "padding"))

        self.assertEqual(len(result["data"]["notes"]), 1)
        self.assertIn("inline style", result["data"]["notes"][0])
        self.assertIn("next scan re-adds it", result["data"]["notes"][0])
        self.assertTrue(any("note:" in line for line in result["lines"][1:]))

    def test_unset_set_sourced_param_has_no_scan_note(self):
        element = elements_db.create_element("card", "flat")
        elements_db.set_param(element["id"], "padding", "4px", source="set")
        result = dispatch_elements(_unset_args("card/flat", "padding"))
        self.assertEqual(result["data"]["notes"], [])

    def test_unset_still_resolves_via_role_pref_adds_a_note_with_unapprove_command(self):
        # Approve "radius" at role scope from one element, then override it
        # on a second element of the same role with its own live value, then
        # unset that override. resolve_all still finds the role pref (it's
        # an independent row), so the CLI must surface a note pointing at
        # the exact `elements unapprove` invocation that would clear it.
        source = elements_db.create_element("button", "primary")
        elements_db.set_param(source["id"], "radius", "4px", source="set")
        prefs_db.approve_element(source["key"], "radius", scope="role")

        overridden = elements_db.create_element("button", "secondary")
        elements_db.set_param(overridden["id"], "radius", "99px", source="set")

        result = dispatch_elements(_unset_args("button/secondary", "radius"))

        notes = result["data"]["notes"]
        self.assertEqual(len(notes), 1)
        self.assertIn("still resolves to 4px via role pref", notes[0])
        self.assertIn("`drift elements unapprove --param radius --scope role --key button/secondary`", notes[0])

    def test_unset_still_resolves_via_global_pref_note_omits_key_flag(self):
        # Global-scope note must not suggest --key (global unapprove never
        # takes one).
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "shadow", "none")
        element = elements_db.create_element("card", "plain")
        elements_db.set_param(element["id"], "shadow", "custom", source="set")

        result = dispatch_elements(_unset_args("card/plain", "shadow"))

        notes = result["data"]["notes"]
        self.assertEqual(len(notes), 1)
        self.assertIn("still resolves to none via global pref", notes[0])
        self.assertIn("`drift elements unapprove --param shadow --scope global`", notes[0])
        self.assertNotIn("--key", notes[0])

    def test_unset_with_no_remaining_pref_has_no_resolves_note(self):
        element = elements_db.create_element("card", "isolated")
        elements_db.set_param(element["id"], "radius", "4px", source="set")
        result = dispatch_elements(_unset_args("card/isolated", "radius"))
        self.assertEqual(result["data"]["notes"], [])


# ---------------------------------------------------------------------------
# CLI: dispatch_elements "unapprove"
# ---------------------------------------------------------------------------

class CliUnapproveTests(DriftDBTestCase):
    def test_unapprove_text_and_json_is_the_removed_row(self):
        element = elements_db.create_element("button", "primary")
        elements_db.set_param(element["id"], "radius", "8px", source="set")
        prefs_db.approve_element(element["key"], "radius", scope="element")

        result = dispatch_elements(_unapprove_args("radius", "element", key="button/primary"))

        self.assertEqual(result["kind"], "message")
        self.assertEqual(
            result["text"],
            "Unapproved radius at scope=element (button/primary) (was 8px)",
        )
        self.assertEqual(result["data"]["value"], "8px")
        self.assertEqual(result["data"]["scope"], "element")
        self.assertEqual(result["data"]["scope_key"], "button/primary")

    def test_unapprove_global_without_key_works(self):
        prefs_db.upsert_pref("global", GLOBAL_SCOPE_KEY, "radius", "4px")
        result = dispatch_elements(_unapprove_args("radius", "global", key=None))
        self.assertEqual(result["kind"], "message")
        self.assertEqual(
            result["text"],
            "Unapproved radius at scope=global (global) (was 4px)",
        )

    def test_unapprove_role_without_key_is_an_error(self):
        result = dispatch_elements(_unapprove_args("radius", "role", key=None))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: --scope role requires --key.")

    def test_unapprove_element_without_key_is_an_error(self):
        result = dispatch_elements(_unapprove_args("radius", "element", key=None))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: --scope element requires --key.")

    def test_unapprove_no_matching_pref_global(self):
        result = dispatch_elements(_unapprove_args("never-approved", "global", key=None))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: no global pref for 'never-approved'.")

    def test_unapprove_no_matching_pref_element_includes_scope_key_suffix(self):
        result = dispatch_elements(_unapprove_args("radius", "element", key="button/primary"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(
            result["text"],
            "Error: no element pref for 'radius' on button/primary.",
        )

    def test_unapprove_no_matching_pref_role_includes_scope_key_suffix(self):
        # scope_key_for turns "button/primary" into the role "button" for
        # the role-scope lookup — the error text must reflect that derived
        # scope_key, not the raw --key value.
        result = dispatch_elements(_unapprove_args("radius", "role", key="button/primary"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: no role pref for 'radius' on button.")

    def test_unapprove_malformed_key_for_role_scope_is_an_error(self):
        result = dispatch_elements(_unapprove_args("radius", "role", key="noslash"))
        self.assertEqual(result["kind"], "error")
        self.assertIn("Error:", result["text"])


if __name__ == "__main__":
    unittest.main()

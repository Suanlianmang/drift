"""
tests/test_api_finalise_gate.py — PUT /api/<type>/<id> must enforce the same
checklist gate as the CLI (drift/cli/cmd_entities.py) when setting
status="finalised".

Spec (drift.md): finalised is "blocked until every checklist item is done or
na"; force is the escape hatch. The gate applies only to the finalised
status, and "force" is a request flag, never an entity column, so it must not
reach entities_db.update_entity.

Each test drives the pure api.handle() entry point against a scratch DB
(DriftDBTestCase) and re-reads the entity from the DB to assert on persisted
state, not just on the response.
"""

import json

from drift.db import entities as entities_db
from drift.db import quality as quality_db
from drift.server import api

from tests.testutil import DriftDBTestCase


def _put(entity_type_plural: str, entity_id: int, payload: dict):
    """Call api.handle for a PUT; return (status, parsed JSON body)."""
    body = json.dumps(payload).encode()
    status, _headers, raw = api.handle("PUT", f"/api/{entity_type_plural}/{entity_id}", {}, body)
    return status, json.loads(raw)


class FinaliseGateTests(DriftDBTestCase):
    # (singular, plural) pairs exercised by every gate test.
    TYPES = (("screen", "screens"), ("component", "components"), ("flow", "flows"))

    def setUp(self) -> None:
        super().setUp()
        api._elements_css_cache.clear()

    def _status(self, entity_type: str, entity_id: int) -> str:
        return entities_db.get_entity(entity_type, entity_id)["status"]

    def _make(self, entity_type: str) -> dict:
        return entities_db.create_entity(entity_type, "thing")

    def _complete_all(self, entity_type: str, entity_id: int, status: str = "done") -> None:
        for row in quality_db.ensure_checklist(entity_type, entity_id):
            quality_db.set_checklist_item(entity_type, entity_id, row["item"], status)

    def test_finalise_with_pending_items_is_refused(self):
        # Scenario 1: fresh entity has all checklist items pending (lazily
        # seeded). Gate must refuse with 400, list the pending names, and
        # leave the stored status untouched. Catches the bug where the body
        # went straight to update_entity.
        for singular, plural in self.TYPES:
            with self.subTest(entity_type=singular):
                entity = self._make(singular)
                before = self._status(singular, entity["id"])
                status, body = _put(plural, entity["id"], {"status": "finalised"})
                self.assertEqual(status, 400)
                self.assertIsInstance(body["error"], str)
                self.assertIn("pending", body["error"].lower())
                expected_pending = [
                    r["item"] for r in quality_db.ensure_checklist(singular, entity["id"])
                    if r["status"] == "pending"
                ]
                self.assertTrue(expected_pending)
                self.assertEqual(body["pending"], expected_pending)
                self.assertEqual(self._status(singular, entity["id"]), before)
                self.assertNotEqual(self._status(singular, entity["id"]), "finalised")

    def test_finalise_with_one_pending_item_is_refused(self):
        # Boundary n-1: all items done except one. Gate must still block and
        # name exactly that item.
        entity = self._make("screen")
        items = quality_db.ensure_checklist("screen", entity["id"])
        for row in items[1:]:
            quality_db.set_checklist_item("screen", entity["id"], row["item"], "done")
        status, body = _put("screens", entity["id"], {"status": "finalised"})
        self.assertEqual(status, 400)
        self.assertEqual(body["pending"], [items[0]["item"]])
        self.assertNotEqual(self._status("screen", entity["id"]), "finalised")

    def test_finalise_with_all_items_done_succeeds(self):
        # Scenario 2: every item done -> gate passes, status persisted.
        for singular, plural in self.TYPES:
            with self.subTest(entity_type=singular):
                entity = self._make(singular)
                self._complete_all(singular, entity["id"], "done")
                status, body = _put(plural, entity["id"], {"status": "finalised"})
                self.assertEqual(status, 200)
                self.assertEqual(body["status"], "finalised")
                self.assertEqual(self._status(singular, entity["id"]), "finalised")

    def test_finalise_with_all_items_na_succeeds(self):
        # "na" counts as resolved, same as done.
        entity = self._make("screen")
        self._complete_all("screen", entity["id"], "na")
        status, body = _put("screens", entity["id"], {"status": "finalised"})
        self.assertEqual(status, 200)
        self.assertEqual(self._status("screen", entity["id"]), "finalised")

    def test_force_bypasses_gate_and_is_not_passed_to_update(self):
        # Scenario 3: force=true overrides pending items. "force" must be
        # stripped before update_entity, which raises ValueError on unknown
        # fields (that would surface as a 400).
        for singular, plural in self.TYPES:
            with self.subTest(entity_type=singular):
                entity = self._make(singular)
                status, body = _put(plural, entity["id"], {"status": "finalised", "force": True})
                self.assertEqual(status, 200, body)
                self.assertEqual(body["status"], "finalised")
                self.assertNotIn("force", body)
                self.assertEqual(self._status(singular, entity["id"]), "finalised")

    def test_force_false_still_gated(self):
        # force=false must behave like absent force: gate applies.
        entity = self._make("screen")
        status, body = _put("screens", entity["id"], {"status": "finalised", "force": False})
        self.assertEqual(status, 400)
        self.assertNotEqual(self._status("screen", entity["id"]), "finalised")

    def test_approved_with_pending_items_is_not_gated(self):
        # Scenario 4: gate applies only to finalised; approved must pass
        # even with every item pending.
        for singular, plural in self.TYPES:
            with self.subTest(entity_type=singular):
                entity = self._make(singular)
                status, body = _put(plural, entity["id"], {"status": "approved"})
                self.assertEqual(status, 200, body)
                self.assertEqual(self._status(singular, entity["id"]), "approved")

    def test_finalise_nonexistent_entity_returns_404(self):
        # Scenario 5: missing id -> 404, not a gate 400 and not a crash.
        for singular, plural in self.TYPES:
            with self.subTest(entity_type=singular):
                status, body = _put(plural, 9999, {"status": "finalised"})
                self.assertEqual(status, 404)
                self.assertIn("error", body)

    def test_finalise_nonexistent_entity_with_force_returns_404(self):
        # force must not turn a missing entity into success.
        status, _body = _put("screens", 9999, {"status": "finalised", "force": True})
        self.assertEqual(status, 404)

    def test_non_status_update_still_works(self):
        # Scenario 6: ordinary field update untouched by the gate.
        for singular, plural in self.TYPES:
            with self.subTest(entity_type=singular):
                entity = self._make(singular)
                status, body = _put(plural, entity["id"], {"description": "x"})
                self.assertEqual(status, 200, body)
                self.assertEqual(body["description"], "x")
                self.assertEqual(entities_db.get_entity(singular, entity["id"])["description"], "x")


if __name__ == "__main__":
    import unittest
    unittest.main()

"""
tests/test_conditions.py — approval conditions and screen usage context.

Real `python -m drift.cli` subprocesses in a temp project (never ~/.drift or a real .drift/); the
finalise gate on the board path goes through the HTTP API of a real `drift serve`. Conditions are
counted straight from `.drift/design.db` with sqlite3 so a "nothing written" claim is checked at the
table, not through the code under test.

Fixture: screen #1 "S" (a.html) with a rationale stored; component #1 "C".
"""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ConditionsBase(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.server = None
        self.base = None
        self.addCleanup(self._kill_server)

        self.drift("init")
        self.drift("screen-type", "add", "phone", "375x667")
        (self.project / ".drift" / "design" / "a.html").write_text("<!DOCTYPE html><p>x</p>")
        self.drift("screens", "add", "--name", "S", "--file", "a.html", "--screen-type", "phone")
        self.drift("screens", "set", "--id", "1", "--rationale", "why")
        self.drift("components", "add", "--name", "C", "--force")

    def _env(self):
        return dict(os.environ, PYTHONPATH=str(REPO))

    def _kill_server(self):
        if self.server is not None and self.server.poll() is None:
            self.server.kill()
            self.server.wait(timeout=10)

    def run_drift(self, *args):
        return subprocess.run([sys.executable, "-m", "drift.cli", *args], cwd=self.project,
                              capture_output=True, text=True, timeout=60, env=self._env())

    def drift(self, *args):
        """Run expecting exit 0; returns stdout."""
        res = self.run_drift(*args)
        self.assertEqual(res.returncode, 0, f"drift {args} failed:\n{res.stdout}\n{res.stderr}")
        return res.stdout

    def drift_fails(self, *args):
        """Run expecting exit 1; returns stdout + stderr (where the error text lands is not the point)."""
        res = self.run_drift(*args)
        self.assertEqual(res.returncode, 1, f"drift {args} should fail:\n{res.stdout}\n{res.stderr}")
        return res.stdout + res.stderr

    def conditions(self):
        """All rows of approval_conditions, read directly from the DB, by id."""
        conn = sqlite3.connect(self.project / ".drift" / "design.db")
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM approval_conditions ORDER BY id")]
        finally:
            conn.close()

    def screen_status(self):
        return json.loads(self.drift("--json", "context", "--type", "screen", "--id", "1"))["item"]["status"]

    def start_server(self):
        self.server = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(_free_port())],
            cwd=self.project, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self._env())
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.assertIsNone(self.server.poll(), "server exited before it was running")
            res = self.run_drift("--json", "serve", "--status")
            info = json.loads(res.stdout or "{}")
            if info.get("state") == "running":
                self.base = f"http://127.0.0.1:{info['port']}"
                return
            time.sleep(0.2)
        self.fail("server never reported state running")

    def api(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, method=method, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())


class ApproveWithConditions(ConditionsBase):
    def test_approve_records_conditions_dedups_and_survives_exploring(self):
        # Goal: happy path of the whole lifecycle short of finalise. Approve with two conditions ->
        # two open rows, the summary line, and the OPEN CONDITIONS block in `drift context`. Re-approve
        # with one repeated text (other case + padding) and one new -> only the new one is added
        # (a broken dedup would give 4 rows). Going back to exploring must keep rows open (a bug that
        # clears them on status change would drop to 0) and `tree` must show them.
        out = self.drift("screens", "set", "--id", "1", "--status", "approved",
                         "--condition", "desktop only", "--condition", "mobile TBD")
        self.assertIn("Open conditions: #1 desktop only; #2 mobile TBD", out)
        self.assertEqual([(c["text"], c["status"]) for c in self.conditions()],
                         [("desktop only", "open"), ("mobile TBD", "open")])
        ctx = self.drift("context", "--type", "screen", "--id", "1")
        self.assertIn("OPEN CONDITIONS", ctx)
        self.assertIn("#1  desktop only", ctx)

        self.drift("screens", "set", "--id", "1", "--status", "approved",
                   "--condition", "  DESKTOP only ", "--condition", "dark mode")
        self.assertEqual([c["text"] for c in self.conditions()], ["desktop only", "mobile TBD", "dark mode"])

        out = self.drift("screens", "set", "--id", "1", "--status", "exploring")
        self.assertIn("Open conditions:", out)
        self.assertEqual({c["status"] for c in self.conditions()}, {"open"})
        self.assertEqual(self.screen_status(), "exploring")
        self.assertIn("Open conditions: #1 desktop only; #2 mobile TBD; #3 dark mode", self.drift("tree"))

        # approval_conditions has no FK (mixed entity types), so delete_entity must remove the rows
        # itself; a miss leaves orphans nothing ever shows again.
        self.drift("screens", "delete", "--id", "1")
        self.assertEqual(self.conditions(), [])

    def test_condition_without_approved_and_failed_approve_write_nothing(self):
        # Goal: validation errors must leave no partial state. (a) --condition with --status exploring
        # or with no --status -> exit 1 with the spec message, zero rows. (b) approve + --condition on
        # a screen WITHOUT rationale fails on the rationale rule; the condition insert must roll back
        # with it (rows = 0, status unchanged). A non-atomic impl would leave an orphan open condition.
        for args in (("--status", "exploring"), ()):
            err = self.drift_fails("screens", "set", "--id", "1", "--condition", "x", *args)
            self.assertIn("--condition needs --status approved.", err)
        self.assertEqual(self.conditions(), [])

        self.drift("screens", "add", "--name", "NoRationale")  # screen #2, no rationale
        err = self.drift_fails("screens", "set", "--id", "2", "--status", "approved", "--condition", "x")
        self.assertIn("rationale", err.lower())
        self.assertEqual(self.conditions(), [])
        status = json.loads(self.drift("--json", "context", "--type", "screen", "--id", "2"))["item"]["status"]
        self.assertEqual(status, "exploring")


class FinaliseGate(ConditionsBase):
    def test_finalise_refused_while_open_on_cli_and_api_then_allowed_after_close(self):
        # Goal: the single gate in update_entity covers both CLI and board API. With two open
        # conditions both paths refuse with the same plural message and status stays approved; API
        # answers 400. Resolve one, waive the other (note stored), re-resolving errors "already
        # resolved". Only then finalise succeeds. Single-open case checks singular wording.
        self.start_server()
        self.drift("screens", "set", "--id", "1", "--status", "approved",
                   "--condition", "desktop only", "--condition", "mobile TBD")
        plural = ("Screen 1 has 2 open conditions: #1 desktop only; #2 mobile TBD. "
                  "Resolve or waive them before marking it finalised.")

        err = self.drift_fails("screens", "set", "--id", "1", "--status", "finalised")
        self.assertIn(plural, err)
        status, body = self.api("PUT", "/api/screens/1", {"status": "finalised"})
        self.assertEqual(status, 400)
        self.assertIn(plural, body["error"])
        self.assertEqual(self.screen_status(), "approved")

        out = self.drift("screens", "resolve-condition", "--condition-id", "1", "--note", "shipped")
        self.assertIn("Condition #1 resolved: desktop only", out)
        err = self.drift_fails("screens", "resolve-condition", "--condition-id", "1")
        self.assertIn("Condition 1 is already resolved.", err)

        singular = ("Screen 1 has 1 open condition: #2 mobile TBD. "
                    "Resolve or waive it before marking it finalised.")
        status, body = self.api("PUT", "/api/screens/1", {"status": "finalised"})
        self.assertEqual((status, body["error"]), (400, singular))

        self.drift("screens", "resolve-condition", "--condition-id", "2", "--waive", "--note", "dropped")
        rows = self.conditions()
        self.assertEqual([(r["status"], r["note"]) for r in rows], [("resolved", "shipped"), ("waived", "dropped")])
        self.assertTrue(all(r["closed_at"] for r in rows))

        self.drift("screens", "set", "--id", "1", "--status", "finalised")
        self.assertEqual(self.screen_status(), "finalised")

    def test_api_validates_conditions_and_gate_covers_components(self):
        # Goal: the board path binds `conditions` straight from the JSON body, so its validation is
        # checked there, not only through the CLI. Bad shapes and conditions without approved -> 400,
        # zero rows; approved + conditions -> 200 and rows added. Then the gate is generic over type:
        # a component with an open condition is refused finalise until it is resolved.
        self.start_server()
        for body, message in (
            ({"status": "approved", "conditions": "x"}, "conditions must be a list of strings"),
            ({"status": "approved", "conditions": [""]}, "Condition text must not be empty."),
            ({"conditions": ["x"]}, "Conditions can only be added together with status approved."),
        ):
            status, res = self.api("PUT", "/api/screens/1", body)
            self.assertEqual(status, 400, body)
            self.assertIn(message, res["error"])
        self.assertEqual(self.conditions(), [])

        status, _ = self.api("PUT", "/api/screens/1", {"status": "approved", "conditions": ["mobile TBD"]})
        self.assertEqual(status, 200)
        self.assertEqual([(c["entity_type"], c["text"]) for c in self.conditions()], [("screen", "mobile TBD")])

        self.drift("components", "set", "--id", "1", "--rationale", "why")
        self.drift("components", "set", "--id", "1", "--status", "approved", "--condition", "dark mode")
        err = self.drift_fails("components", "set", "--id", "1", "--status", "finalised")
        self.assertIn("Component 1 has 1 open condition: #2 dark mode.", err)
        self.drift("components", "resolve-condition", "--condition-id", "2")
        self.drift("components", "set", "--id", "1", "--status", "finalised")


class ApiFieldWhitelist(ConditionsBase):
    def test_put_rejects_keys_outside_the_editable_fields(self):
        # Goal: PUT /api/<type>/:id used to spread the JSON body as **kwargs into
        # entities_db.update_entity, so a body key could bind a function parameter: `db_path` made
        # the server open an arbitrary SQLite file, `log_board` crashed it with a 500. Both must now
        # be refused with 400 and leave the entity unchanged; a real field still saves.
        self.start_server()
        bogus = self.project / "other.db"
        for body in ({"db_path": str(bogus)}, {"log_board": True}, {"name": "X", "db_path": str(bogus)}):
            status, res = self.api("PUT", "/api/screens/1", body)
            self.assertEqual(status, 400, body)
            self.assertIn("Unknown field(s):", res["error"])
        self.assertFalse(bogus.exists(), "server opened the db_path from the request body")
        name = json.loads(self.drift("--json", "context", "--type", "screen", "--id", "1"))["item"]["name"]
        self.assertEqual(name, "S")

        status, res = self.api("PUT", "/api/screens/1", {"name": "S2", "force": True})
        self.assertEqual((status, res["name"]), (200, "S2"))


if __name__ == "__main__":
    unittest.main()

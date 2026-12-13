"""
tests/test_board_verdicts.py — the board's verdict / chosen / status / review deltas.

Every test runs in a fresh scratch project (never ~/.drift or a real .drift/).
Setup is the real CLI (`python -m drift.cli`); board actions go through the real
HTTP API of a real `drift serve` child; results are read back through the API
and `drift context`.

Fixture (built once per class by setUpClass, copied per test): screen #1 "S" with two variants: #1 (a.html, label v1,
selected by `screens add`) and #2 (b.html, label v2, NOT selected).

What is pinned down:
  - POST /api/variants/{id}/verdict: outcome mapping, note trimming, validation.
  - PUT /api/variants/{id}/select logs 'chosen' only on a real change.
  - PUT /api/screens/{id} logs 'status' / 'review' only on a real change,
    including into and out of 'finalised' (which refuses ordinary deltas).
  - CLI writes do NOT produce board deltas (only the board does).
  - `drift context` shows the latest verdict per variant and keeps board
    deltas out of OPEN QUESTIONS.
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
CMD_TIMEOUT = 60
SERVER_TIMEOUT = 15

BOARD_TYPES = {"verdict", "chosen", "status", "review"}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class BoardVerdictsBase(unittest.TestCase):
    template = None

    @classmethod
    def setUpClass(cls):
        # Build the seeded project once per class; each test copies it. Fixture is
        # created with the real CLI, so it is identical to a per-test build.
        cls.template = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.template, ignore_errors=True)
        cls._drift_in(cls.template, "init")
        cls._drift_in(cls.template, "screen-type", "add", "phone", "375x667")
        for name in ("a.html", "b.html"):
            (cls.template / ".drift" / "design" / name).write_text("<!DOCTYPE html><p>x</p>")
        cls._drift_in(cls.template, "screens", "add", "--name", "S", "--file", "a.html", "--screen-type", "phone")
        cls._drift_in(cls.template, "add-variant", "--type", "screen", "--id", "1", "--file", "b.html",
                      "--label", "v2", "--screen-type", "phone")
        # Fold the WAL into the main DB file so the copy is a single clean file.
        db = sqlite3.connect(cls.template / ".drift" / "design.db")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.close()

    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.server = None
        self.addCleanup(self._kill_server)

        shutil.rmtree(self.project)
        shutil.copytree(self.template, self.project)
        self.base = self._start_server()

    @classmethod
    def _drift_in(cls, project, *args):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        res = subprocess.run([sys.executable, "-m", "drift.cli", *args], cwd=project,
                             capture_output=True, text=True, timeout=CMD_TIMEOUT, env=env)
        assert res.returncode == 0, f"drift {args} failed:\n{res.stdout}\n{res.stderr}"
        return res.stdout

    # ---- helpers -------------------------------------------------------

    def _env(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return env

    def _kill_server(self):
        if self.server is not None and self.server.poll() is None:
            self.server.kill()
            self.server.wait(timeout=10)

    def drift(self, *args, ok=(0,)):
        res = subprocess.run([sys.executable, "-m", "drift.cli", *args], cwd=self.project,
                             capture_output=True, text=True, timeout=CMD_TIMEOUT, env=self._env())
        self.assertIn(res.returncode, ok, f"drift {args} failed:\n{res.stdout}\n{res.stderr}")
        return res.stdout

    def _start_server(self):
        port = _free_port()
        self.server = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(port)],
            cwd=self.project, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self._env())
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + SERVER_TIMEOUT
        while time.monotonic() < deadline:
            self.assertIsNone(self.server.poll(), "server exited before it was running")
            try:
                with urllib.request.urlopen(base + "/", timeout=2) as r:
                    if r.status == 200:
                        return base
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.05)
        self.fail("server never answered")

    def api(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, method=method, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def deltas(self, types=None):
        """Screen #1's deltas, oldest first, optionally filtered by type."""
        status, rows = self.api("GET", "/api/screens/1/deltas")
        self.assertEqual(status, 200)
        rows = sorted(rows, key=lambda d: d["id"])
        return [d for d in rows if types is None or d["type"] in types]

    def context(self):
        return json.loads(self.drift("--json", "context", "--type", "screen", "--id", "1"))

    def verdicts_by_variant(self):
        return {v["id"]: v["verdict"] for v in self.context()["item"]["variants"]}

    def verdict(self, variant_id, outcome, note=None):
        body = {"outcome": outcome}
        if note is not None:
            body["note"] = note
        return self.api("POST", f"/api/variants/{variant_id}/verdict", body)

    def finalise(self):
        self.drift("screens", "set", "--id", "1", "--rationale", "why", "--status", "finalised")


class VerdictEndpoint(BoardVerdictsBase):
    def test_each_outcome_maps_to_delta_outcome_type(self):
        # The endpoint takes the stored outcome words directly; each must round-trip unchanged.
        for outcome in ("accepted", "revised", "rejected"):
            with self.subTest(outcome=outcome):
                status, delta = self.verdict(1, outcome)
                self.assertEqual(status, 201)
                self.assertEqual(delta["type"], "verdict")
                self.assertEqual(delta["outcome_type"], outcome)
                self.assertEqual(delta["variant_id"], 1)
                self.assertEqual(delta["entity_type"], "screen")
                self.assertEqual(delta["entity_id"], 1)
        self.assertEqual(len(self.deltas({"verdict"})), 3)

    def test_target_is_label_or_falls_back_to_file(self):
        # Label wins; with no label the file name identifies the variant.
        status, delta = self.verdict(2, "accepted")
        self.assertEqual((status, delta["target"]), (201, "v2"))
        self.drift("add-variant", "--type", "screen", "--id", "1", "--file", "a.html",
                   "--screen-type", "phone")
        unlabeled = [v for v in self.context()["item"]["variants"] if not v["label"]]
        self.assertEqual(len(unlabeled), 1)
        status, delta = self.verdict(unlabeled[0]["id"], "accepted")
        self.assertEqual(status, 201)
        self.assertEqual(delta["target"], unlabeled[0]["file"])

    def test_note_is_trimmed_and_stored_as_reason(self):
        status, delta = self.verdict(1, "accepted", "  tight spacing works \n")
        self.assertEqual(status, 201)
        self.assertEqual(delta["reason"], "tight spacing works")

    def test_empty_missing_whitespace_and_null_note_give_null_reason(self):
        # Each way of saying "no note" must land as NULL, never "" — render.py
        # tests truthiness but the DB should not hold empty strings.
        for label, body in (("missing", {"outcome": "accepted"}),
                            ("empty", {"outcome": "accepted", "note": ""}),
                            ("whitespace", {"outcome": "accepted", "note": " \t\n "}),
                            ("null", {"outcome": "accepted", "note": None})):
            with self.subTest(note=label):
                status, delta = self.api("POST", "/api/variants/1/verdict", body)
                self.assertEqual(status, 201)
                self.assertIsNone(delta["reason"])

    def test_bad_outcome_is_400_and_logs_nothing(self):
        # Includes the old board words (keep/revise/drop), wrong case, empty, a missing
        # outcome, and non-strings (an unhashable list/dict must give 400, not a crash).
        for bad in ({"outcome": "maybe"}, {"outcome": "keep"}, {"outcome": "revise"}, {"outcome": "drop"},
                    {"outcome": "ACCEPTED"}, {"outcome": ""}, {"outcome": None}, {"outcome": 1},
                    {"outcome": True}, {"outcome": ["accepted"]}, {"outcome": {"a": 1}}, {}):
            with self.subTest(body=bad):
                status, body = self.api("POST", "/api/variants/1/verdict", bad)
                self.assertEqual(status, 400)
                self.assertIn("error", body)
        self.assertEqual(self.deltas({"verdict"}), [])

    def test_non_string_note_is_400(self):
        for note in (5, ["x"], {"a": 1}, True):
            with self.subTest(note=note):
                status, _ = self.api("POST", "/api/variants/1/verdict", {"outcome": "accepted", "note": note})
                self.assertEqual(status, 400)
        self.assertEqual(self.deltas({"verdict"}), [])

    def test_non_object_or_invalid_json_body_is_400(self):
        for raw in (b"[1]", b"not json", b'"keep"'):
            with self.subTest(raw=raw):
                req = urllib.request.Request(self.base + "/api/variants/1/verdict", method="POST", data=raw,
                                             headers={"Content-Type": "application/json"})
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(req, timeout=10)
                self.assertEqual(cm.exception.code, 400)

    def test_unknown_variant_is_404(self):
        status, _ = self.verdict(999, "accepted")
        self.assertEqual(status, 404)
        # Unknown variant is checked before the outcome: still 404, not 400.
        status, _ = self.api("POST", "/api/variants/999/verdict", {"outcome": "nope"})
        self.assertEqual(status, 404)
        self.assertEqual(self.deltas({"verdict"}), [])

    def test_finalised_entity_is_400_and_logs_nothing(self):
        # Finalised entities are locked; a verdict must not slip past that.
        self.finalise()
        status, body = self.verdict(1, "accepted", "late")
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        self.assertEqual(self.deltas({"verdict"}), [])

    def test_reopening_entity_allows_verdict_again(self):
        # Boundary: the lock is tied to status, not permanent.
        self.finalise()
        self.assertEqual(self.api("PUT", "/api/screens/1", {"status": "exploring"})[0], 200)
        self.assertEqual(self.verdict(1, "accepted")[0], 201)


class SelectEndpoint(BoardVerdictsBase):
    def test_selecting_other_variant_logs_chosen(self):
        status, entity = self.api("PUT", "/api/variants/2/select")
        self.assertEqual(status, 200)
        self.assertEqual(entity["selected_file"], "b.html")
        chosen = self.deltas({"chosen"})
        self.assertEqual(len(chosen), 1)
        self.assertEqual(chosen[0]["target"], "v2")
        self.assertEqual(chosen[0]["variant_id"], 2)
        self.assertIsNone(chosen[0]["outcome_type"])

    def test_reselecting_chosen_variant_logs_nothing(self):
        # v1 is already selected from `screens add`: a no-op must not clutter the log.
        status, entity = self.api("PUT", "/api/variants/1/select")
        self.assertEqual(status, 200)
        self.assertEqual(entity["selected_file"], "a.html")
        self.assertEqual(self.deltas({"chosen"}), [])

    def test_select_twice_logs_once(self):
        self.api("PUT", "/api/variants/2/select")
        self.api("PUT", "/api/variants/2/select")
        self.assertEqual(len(self.deltas({"chosen"})), 1)

    def test_switch_back_and_forth_logs_each_real_change(self):
        for vid in (2, 1, 2):
            self.api("PUT", f"/api/variants/{vid}/select")
        self.assertEqual([d["variant_id"] for d in self.deltas({"chosen"})], [2, 1, 2])

    def test_unknown_variant_is_404(self):
        status, _ = self.api("PUT", "/api/variants/999/select")
        self.assertEqual(status, 404)
        self.assertEqual(self.deltas({"chosen"}), [])

    def test_finalised_entity_is_400_selection_and_log_unchanged(self):
        self.finalise()
        status, _ = self.api("PUT", "/api/variants/2/select")
        self.assertEqual(status, 400)
        self.assertEqual(self.deltas({"chosen"}), [])
        status, entity = self.api("GET", "/api/screens/1")
        self.assertEqual(entity["selected_file"], "a.html")


class EntityUpdateDeltas(BoardVerdictsBase):
    def test_status_change_logs_from_to_and_rationale_as_reason(self):
        status, _ = self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "clearest hierarchy"})
        self.assertEqual(status, 200)
        rows = self.deltas({"status"})
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["from_val"], rows[0]["to_val"]), ("exploring", "approved"))
        self.assertEqual(rows[0]["reason"], "clearest hierarchy")

    def test_status_reason_falls_back_to_stored_rationale(self):
        # No rationale sent: a non-exploring target status uses the entity's existing rationale.
        self.api("PUT", "/api/screens/1", {"rationale": "stored"})
        self.api("PUT", "/api/screens/1", {"status": "approved"})
        rows = self.deltas({"status"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reason"], "stored")

    def test_sent_rationale_beats_stored_rationale(self):
        self.api("PUT", "/api/screens/1", {"rationale": "stored"})
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "sent"})
        self.assertEqual(self.deltas({"status"})[0]["reason"], "sent")

    def test_reapprove_logs_stored_rationale(self):
        # approved -> exploring -> approved: the second approval carries the stored rationale.
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "why"})
        self.api("PUT", "/api/screens/1", {"status": "exploring"})
        self.api("PUT", "/api/screens/1", {"status": "approved"})
        self.assertEqual([d["reason"] for d in self.deltas({"status"})], ["why", None, "why"])

    def test_reopen_to_exploring_has_null_reason_despite_stored_rationale(self):
        # Fallback does not apply when the new status is exploring.
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "why"})
        self.api("PUT", "/api/screens/1", {"status": "exploring"})
        self.assertIsNone(self.deltas({"status"})[1]["reason"])

    def test_blank_sent_rationale_gives_null_reason(self):
        # Whitespace rationale cannot approve (400), but one sent while reopening stays null.
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "why"})
        self.api("PUT", "/api/screens/1", {"status": "exploring", "rationale": "   "})
        self.assertIsNone(self.deltas({"status"})[1]["reason"])

    def test_same_status_logs_nothing(self):
        self.api("PUT", "/api/screens/1", {"status": "exploring"})
        self.assertEqual(self.deltas({"status"}), [])

    def test_same_status_with_new_rationale_logs_nothing(self):
        self.api("PUT", "/api/screens/1", {"status": "exploring", "rationale": "r"})
        self.assertEqual(self.deltas({"status"}), [])

    def test_non_status_edit_logs_nothing(self):
        self.api("PUT", "/api/screens/1", {"rationale": "r", "description": "d", "name": "T"})
        self.assertEqual(self.deltas(BOARD_TYPES), [])

    def test_invalid_status_is_400_and_logs_nothing(self):
        status, _ = self.api("PUT", "/api/screens/1", {"status": "bogus"})
        self.assertEqual(status, 400)
        self.assertEqual(self.deltas(BOARD_TYPES), [])

    def test_approve_without_rationale_is_400_and_logs_nothing(self):
        # The update is refused, so no 'status' delta may claim it happened.
        status, _ = self.api("PUT", "/api/screens/1", {"status": "approved"})
        self.assertEqual(status, 400)
        self.assertEqual(self.deltas({"status"}), [])
        self.assertEqual(self.api("GET", "/api/screens/1")[1]["status"], "exploring")

    def test_into_and_out_of_finalised_both_log(self):
        # Finalised entities refuse add_delta; board events must still be recorded both ways.
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "r"})
        self.assertEqual(self.api("PUT", "/api/screens/1", {"status": "finalised"})[0], 200)
        self.assertEqual(self.api("PUT", "/api/screens/1", {"status": "exploring"})[0], 200)
        pairs = [(d["from_val"], d["to_val"]) for d in self.deltas({"status"})]
        self.assertEqual(pairs, [("exploring", "approved"), ("approved", "finalised"), ("finalised", "exploring")])

    def test_exploring_straight_to_finalised_logs(self):
        self.api("PUT", "/api/screens/1", {"status": "finalised", "rationale": "r"})
        rows = self.deltas({"status"})
        self.assertEqual((rows[0]["from_val"], rows[0]["to_val"]), ("exploring", "finalised"))

    def test_needs_review_toggle_logs_marked_and_cleared(self):
        self.api("PUT", "/api/screens/1", {"needs_review": 1})
        self.api("PUT", "/api/screens/1", {"needs_review": 0})
        rows = self.deltas({"review"})
        self.assertEqual([d["to_val"] for d in rows], ["marked", "cleared"])
        self.assertTrue(all(d["from_val"] is None for d in rows))

    def test_needs_review_unchanged_logs_nothing(self):
        # Clearing an unset flag, then setting twice: only the real 0 -> 1 change logs.
        self.api("PUT", "/api/screens/1", {"needs_review": 0})
        self.assertEqual(self.deltas({"review"}), [])
        self.api("PUT", "/api/screens/1", {"needs_review": 1})
        self.api("PUT", "/api/screens/1", {"needs_review": 1})
        self.assertEqual(len(self.deltas({"review"})), 1)

    def test_needs_review_accepts_boolean_true(self):
        # Board may send JSON true; bool() coercion must treat it like 1.
        self.api("PUT", "/api/screens/1", {"needs_review": True})
        self.assertEqual([d["to_val"] for d in self.deltas({"review"})], ["marked"])

    def test_status_and_review_in_one_request_log_both(self):
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "r", "needs_review": 1})
        self.assertEqual(len(self.deltas({"status"})), 1)
        self.assertEqual(len(self.deltas({"review"})), 1)

    def test_review_toggle_on_finalised_logs_nothing_and_is_400(self):
        # Finalised entity only accepts status; needs_review is refused, so no delta.
        self.finalise()
        status, _ = self.api("PUT", "/api/screens/1", {"needs_review": 1})
        self.assertEqual(status, 400)
        self.assertEqual(self.deltas({"review"}), [])

    def test_unknown_entity_is_404(self):
        status, _ = self.api("PUT", "/api/screens/999", {"status": "approved", "rationale": "r"})
        self.assertEqual(status, 404)

    def test_empty_body_is_400(self):
        self.assertEqual(self.api("PUT", "/api/screens/1", {})[0], 400)


class CliDoesNotLogBoardDeltas(BoardVerdictsBase):
    # The CLI is Claude's channel; board deltas record what the USER did on the board.
    # If the CLI wrote them, Claude's own edits would masquerade as user decisions.

    def test_cli_status_rationale_and_review_log_nothing(self):
        self.drift("screens", "set", "--id", "1", "--rationale", "r", "--status", "approved")
        self.drift("screens", "needs-review", "--id", "1")
        self.drift("screens", "clear-needs-review", "--id", "1")
        self.assertEqual(self.deltas(BOARD_TYPES), [])

    def test_cli_finalise_and_reopen_log_nothing(self):
        self.finalise()
        self.drift("screens", "set", "--id", "1", "--status", "exploring")
        self.assertEqual(self.deltas(BOARD_TYPES), [])

    def test_cli_select_variant_logs_nothing(self):
        self.drift("screens", "select-variant", "--variant-id", "2")
        self.assertEqual(self.api("GET", "/api/screens/1")[1]["selected_file"], "b.html")
        self.assertEqual(self.deltas(BOARD_TYPES), [])

    def test_cli_log_note_is_not_a_board_delta(self):
        self.drift("log", "tweaked padding", "--type", "screen", "--id", "1")
        rows = self.deltas()
        self.assertEqual(len(rows), 1)
        self.assertNotIn(rows[0]["type"], BOARD_TYPES)


class TreeFull(BoardVerdictsBase):
    def test_tree_full_recent_changes_exclude_chosen_and_review_only(self):
        # 'chosen' and 'review' are noise in the last-3 list; verdict/status/regular stay.
        self.drift("log", "padding", "--type", "screen", "--id", "1")
        self.verdict(1, "accepted", "ok")
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "r"})
        self.api("PUT", "/api/variants/2/select")
        self.api("PUT", "/api/screens/1", {"needs_review": 1})
        tree = json.loads(self.drift("--json", "tree", "--full"))
        types = [d["type"] for d in tree["screens"][0]["recent_changes"]]
        self.assertEqual(types, ["status", "verdict", "other"])  # newest first, capped at 3

    def test_tree_full_still_limits_to_three_after_exclusion(self):
        for _ in range(5):
            self.drift("log", "n", "--type", "screen", "--id", "1")
            self.api("PUT", "/api/screens/1", {"needs_review": 1})
            self.api("PUT", "/api/screens/1", {"needs_review": 0})
        tree = json.loads(self.drift("--json", "tree", "--full"))
        changes = tree["screens"][0]["recent_changes"]
        self.assertEqual([d["type"] for d in changes], ["other"] * 3)


class ContextShowsVerdicts(BoardVerdictsBase):
    def test_variant_without_verdict_has_null(self):
        self.assertEqual(self.verdicts_by_variant(), {1: None, 2: None})

    def test_verdict_carries_outcome_reason_and_timestamp(self):
        self.verdict(2, "accepted", "  great  ")
        v = self.verdicts_by_variant()
        self.assertIsNone(v[1])
        self.assertEqual(v[2]["outcome_type"], "accepted")
        self.assertEqual(v[2]["reason"], "great")
        self.assertTrue(v[2]["created_at"])

    def test_latest_verdict_wins(self):
        # drop -> revise -> keep on the same variant: only the last counts.
        # Sensitive to ORDER BY / dict overwrite order in _latest_verdicts.
        self.verdict(1, "rejected", "first")
        self.verdict(1, "revised", "second")
        self.verdict(1, "accepted", "third")
        v = self.verdicts_by_variant()[1]
        self.assertEqual((v["outcome_type"], v["reason"]), ("accepted", "third"))

    def test_latest_wins_even_when_other_variant_interleaved(self):
        self.verdict(1, "accepted", "one-a")
        self.verdict(2, "rejected", "two-a")
        self.verdict(1, "revised", "one-b")
        v = self.verdicts_by_variant()
        self.assertEqual((v[1]["outcome_type"], v[1]["reason"]), ("revised", "one-b"))
        self.assertEqual((v[2]["outcome_type"], v[2]["reason"]), ("rejected", "two-a"))

    def test_later_note_less_verdict_replaces_earlier_note(self):
        self.verdict(1, "accepted", "old note")
        self.verdict(1, "rejected")
        v = self.verdicts_by_variant()[1]
        self.assertEqual(v["outcome_type"], "rejected")
        self.assertIsNone(v["reason"])

    def test_cli_log_with_outcome_on_variant_is_not_a_verdict(self):
        # Only type='verdict' deltas count; a normal logged delta with an outcome must not
        # appear as the variant's verdict.
        self.drift("log", "tried it", "--type", "screen", "--id", "1", "--variant-id", "1",
                   "--outcome", "accepted")
        self.assertEqual(self.verdicts_by_variant(), {1: None, 2: None})

    def test_text_context_shows_verdict_beside_variant(self):
        self.verdict(1, "accepted", "solid")
        self.verdict(2, "revised")
        out = self.drift("context", "--type", "screen", "--id", "1")
        self.assertIn('kept: "solid"', out)
        self.assertIn("revised", out)

    def test_board_types_not_in_open_questions(self):
        # Board deltas have no outcome_type (chosen/status/review) or carry it inline
        # (verdict); none may be listed as an unanswered question.
        self.verdict(1, "accepted", "ok")
        self.api("PUT", "/api/variants/2/select")
        self.api("PUT", "/api/screens/1", {"status": "approved", "rationale": "r"})
        self.api("PUT", "/api/screens/1", {"needs_review": 1})
        self.assertEqual({d["type"] for d in self.deltas()}, BOARD_TYPES)
        out = self.drift("context", "--type", "screen", "--id", "1")
        self.assertNotIn("OPEN QUESTIONS", out)
        # But they do appear in the history section.
        for word in ("verdict", "chosen", "status", "review"):
            self.assertIn(word, out)

    def test_regular_unanswered_delta_still_an_open_question(self):
        # Control: the filter must exclude only board types, not every outcome-less delta.
        self.drift("log", "tweaked padding", "--type", "screen", "--id", "1")
        self.verdict(1, "accepted")
        out = self.drift("context", "--type", "screen", "--id", "1")
        self.assertIn("OPEN QUESTIONS", out)
        questions = out.split("OPEN QUESTIONS")[1].split("--- GENERATE")[0]
        self.assertIn("other", questions)
        self.assertNotIn("verdict", questions)


if __name__ == "__main__":
    unittest.main()

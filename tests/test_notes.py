"""
tests/test_notes.py — design notes: review and handoff notes (free-form, separate from approval
conditions), and how they reach Claude through `drift context`.

Every test runs in a fresh scratch project (never ~/.drift or a real .drift/). Setup is the
real CLI (`python -m drift.cli`); board actions go through the real HTTP API of a real
`drift serve` child; results are read back through the API and `drift context`.

Fixture (built once per class by setUpClass, copied per test): screen #1 "S" with variants #1 (a.html, v1) and #2 (b.html, v2);
screen #2 "T" with variant #3 (c.html, v1); flow #1 "F".

What is pinned down:
  - A board note shows under OPEN NOTES and once in SINCE LAST CONTEXT; a note Claude resolves
    leaves OPEN NOTES silently, a note the user resolves is reported back to Claude.
  - Notes are allowed on a finalised entity; a bad variant tag is refused and writes nothing.
  - Body length bounds and unknown note ids.

The stamp clock has one-second resolution and `resolved_at > read_at` is strict, so tests that
need "after the last context read" sleep past the second boundary (STAMP_TICK).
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
STAMP_TICK = 1.1


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class NotesBase(unittest.TestCase):
    template = None

    @classmethod
    def setUpClass(cls):
        # Build the seeded project once per class; each test copies it. Fixture is
        # created with the real CLI, so it is identical to a per-test build.
        cls.template = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.template, ignore_errors=True)
        cls._drift_in(cls.template, "init")
        cls._drift_in(cls.template, "screen-type", "add", "phone", "375x667")
        for name in ("a.html", "b.html", "c.html"):
            (cls.template / ".drift" / "design" / name).write_text("<!DOCTYPE html><p>x</p>")
        cls._drift_in(cls.template, "screens", "add", "--name", "S", "--file", "a.html", "--screen-type", "phone")
        cls._drift_in(cls.template, "add-variant", "--type", "screen", "--id", "1", "--file", "b.html",
                      "--label", "v2", "--screen-type", "phone")
        cls._drift_in(cls.template, "screens", "add", "--name", "T", "--file", "c.html", "--screen-type", "phone")
        cls._drift_in(cls.template, "flows", "add", "--name", "F")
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

    def post_note(self, entity="screens", entity_id=1, body="a note", kind="review", variant_id=None):
        payload = {"body": body, "kind": kind}
        if variant_id is not None:
            payload["variant_id"] = variant_id
        return self.api("POST", f"/api/{entity}/{entity_id}/notes", payload)

    def notes(self, entity="screens", entity_id=1):
        status, rows = self.api("GET", f"/api/{entity}/{entity_id}/notes")
        self.assertEqual(status, 200)
        return rows

    def context_json(self, entity_type="screen", entity_id=1):
        """One `drift context --json` read. Every read stamps 'last read', so count them."""
        return json.loads(self.drift("--json", "context", "--type", entity_type, "--id", str(entity_id)))

    def context_text(self, entity_type="screen", entity_id=1):
        return self.drift("context", "--type", entity_type, "--id", str(entity_id))


class NoteRoundTrip(NotesBase):
    def test_board_note_reaches_claude_once_and_resolution_is_reported_only_when_user_resolves(self):
        # Scenario: user leaves notes on the board; Claude reads context between steps.
        #   read 1 (first ever, no SINCE block) -> read 2 (sees the new note once)
        #   -> Claude resolves one note, user resolves another -> read 3.
        # Bug classes caught: notes missing from context, re-reported on every read (watermark
        # not advanced), Claude's own resolve echoed back as news, user resolve never surfaced,
        # resolved notes left in OPEN NOTES.
        status, first = self.post_note(body="header too tall", variant_id=2)
        self.assertEqual(status, 201)
        self.assertEqual((first["author"], first["variant_id"], first["variant_label"]), ("user", 2, "v2"))
        status, claude_resolved = self.post_note(body="spacing is off")
        status, user_resolved = self.post_note(body="logo too small")

        data = self.context_json()
        self.assertIsNone(data["since"])  # first read: no SINCE block
        self.assertEqual({n["id"] for n in data["notes"]},
                         {first["id"], claude_resolved["id"], user_resolved["id"]})

        time.sleep(STAMP_TICK)
        status, late = self.post_note(body="footer clipped", variant_id=2)
        data = self.context_json()
        # Only the note added after read 1 is news; the first three are not repeated.
        self.assertEqual([n["id"] for n in data["since"]["notes_added"]], [late["id"]])
        self.assertEqual(data["since"]["notes_resolved"], [])

        time.sleep(STAMP_TICK)  # resolutions must land strictly after read 2's stamp
        self.drift("note", "resolve", "--id", str(claude_resolved["id"]))
        status, resolved = self.api("PUT", f"/api/notes/{user_resolved['id']}", {"resolved": True})
        self.assertEqual(status, 200)
        self.assertEqual(resolved["resolved_by"], "user")
        self.assertIsNotNone(resolved["resolved_at"])

        text = self.context_text()
        # Open notes: first + late. Both resolved notes are gone from the block.
        self.assertIn("OPEN NOTES (2):", text)
        self.assertIn("header too tall", text)
        self.assertIn("footer clipped", text)
        open_block = text.split("OPEN NOTES")[1].split("\n\n")[0]
        self.assertNotIn("spacing is off", open_block)
        self.assertNotIn("logo too small", open_block)
        # The user's resolve is reported; Claude's own resolve is not; nothing is re-announced.
        self.assertIn(f"resolved  n#{user_resolved['id']}", text)
        self.assertNotIn(f"n#{claude_resolved['id']}", text)
        self.assertNotIn(f"note  n#{late['id']}", text)

        # Same facts in the JSON shape.
        by_id = {n["id"]: n for n in self.notes()}
        self.assertEqual(by_id[claude_resolved["id"]]["resolved_by"], "claude")
        self.assertIsNone(by_id[first["id"]]["resolved_at"])


class NoteTargets(NotesBase):
    def test_finalised_entity_takes_notes_but_bad_variant_tags_are_refused(self):
        # Scenario: notes are the one thing a finalised entity still accepts (that is when
        # handoff matters). A variant tag must belong to this entity, and flows have no variants.
        # Bug classes caught: finalised lock leaking into notes, tag from another entity
        # accepted, variant tag on a flow accepted, failed adds leaving rows behind.
        self.drift("screens", "set", "--id", "1", "--status", "finalised", "--rationale", "done")
        self.assertEqual(self.post_note(body="after finalise")[0], 201)
        self.drift("note", "add", "--type", "screen", "--id", "1", "--handoff", "ship it")
        self.assertEqual([(n["kind"], n["author"]) for n in self.notes()][-2:],
                         [("review", "user"), ("handoff", "claude")])
        count = len(self.notes())

        status, body = self.post_note(body="wrong owner", variant_id=3)  # variant #3 belongs to screen #2
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        status, body = self.post_note("flows", 1, body="tag on flow", variant_id=1)
        self.assertEqual(status, 400)
        self.drift("note", "add", "--type", "flow", "--id", "1", "--variant", "1", "tag on flow", ok=(1,))
        self.assertEqual(len(self.notes()), count)
        self.assertEqual(self.notes("flows", 1), [])

    def test_body_length_bounds_and_unknown_note_id(self):
        # Boundary: 2000 chars ok, 2001 and blank-after-strip refused; a refused body writes nothing.
        # PUT on a missing note id is 404, not a crash or an upsert.
        self.assertEqual(self.post_note(body="x" * 2000)[0], 201)
        self.assertEqual(self.post_note(body="x" * 2001)[0], 400)
        self.assertEqual(self.post_note(body="  \n\t ")[0], 400)
        self.assertEqual(len(self.notes()), 1)
        self.assertEqual(self.api("PUT", "/api/notes/9999", {"resolved": True})[0], 404)


class ClaudeNotesAreNotNews(NotesBase):
    def test_claude_authored_note_never_appears_in_notes_added(self):
        # Scenario: Claude writes a note (CLI, tagged with variant id 2), the user writes one
        # (board); the next context read reports only the user's. Bug caught: Claude being told
        # about its own notes as if the user had added them (author filter missing).
        self.context_json()  # read 1 stamps the watermark
        self.drift("note", "add", "--type", "screen", "--id", "1", "--variant", "2", "claude says")
        status, user_note = self.post_note(body="user says")
        self.assertEqual(status, 201)
        by_body = {n["body"]: n for n in self.notes()}
        self.assertEqual((by_body["claude says"]["author"], by_body["claude says"]["variant_id"]),
                         ("claude", 2))
        data = self.context_json()
        self.assertEqual([n["id"] for n in data["since"]["notes_added"]], [user_note["id"]])
        self.assertEqual(len(data["notes"]), 2)  # it is still a note, just not news


class NoteLifecycle(NotesBase):
    def test_deleting_entity_deletes_notes_and_deleting_variant_keeps_note_untagged(self):
        # Scenario: variant #2 is removed -> note survives with variant_id NULL (FK SET NULL),
        # it must not vanish or block the delete. Entity #2 is deleted -> its notes go too
        # (no orphan rows reachable by a recycled id). Notes of other entities are untouched.
        status, tagged = self.post_note(body="about v2", variant_id=2)
        self.assertEqual(status, 201)
        self.post_note("screens", 2, body="on T")
        self.drift("screens", "remove-variant", "--variant-id", "2")
        remaining = self.notes()
        self.assertEqual([(n["id"], n["variant_id"], n["variant_label"]) for n in remaining],
                         [(tagged["id"], None, None)])

        self.drift("screens", "delete", "--id", "2")
        self.drift("screens", "add", "--name", "U", "--file", "c.html", "--screen-type", "phone")
        new_id = max(s["id"] for s in self.api("GET", "/api/screens")[1])
        self.assertEqual(self.notes("screens", new_id), [])
        self.assertEqual(len(self.notes()), 1)

    def test_resolve_is_idempotent_and_unresolve_reopens_the_note(self):
        # Scenario: resolving twice keeps the first stamp and resolver (a later resolver, e.g.
        # claude, must not steal it); {resolved:false} clears both fields and OPEN NOTES lists
        # the note again. Bugs caught: stamp overwritten, half-cleared state, note stays hidden.
        status, note = self.post_note(body="fix alignment")
        self.assertEqual(status, 201)
        url = f"/api/notes/{note['id']}"
        status, first = self.api("PUT", url, {"resolved": True})
        self.assertEqual((status, first["resolved_by"]), (200, "user"))
        time.sleep(STAMP_TICK)
        self.drift("note", "resolve", "--id", str(note["id"]))  # second resolve, by claude
        again = self.notes()[0]
        self.assertEqual((again["resolved_at"], again["resolved_by"]),
                         (first["resolved_at"], "user"))
        self.assertNotIn("OPEN NOTES", self.context_text())

        status, reopened = self.api("PUT", url, {"resolved": False})
        self.assertEqual(status, 200)
        self.assertIsNone(reopened["resolved_at"])
        self.assertIsNone(reopened["resolved_by"])
        text = self.context_text()
        self.assertIn("OPEN NOTES (1):", text)
        self.assertIn("fix alignment", text)


if __name__ == "__main__":
    unittest.main()

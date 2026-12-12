"""
tests/test_cmd_screenshot_variant_id.py — coverage for batch 2 item 5:
`drift screenshot --variant-id N` no longer requiring --type up front
(drift/cli/cmd_top.py's _cmd_screenshot).

Variant ids are plain and unique across all three types (one variants
table), so --variant-id needs no --type and refuses it.

Chrome is faked throughout (no subprocess spawn); the server is never
"running" (port stays None) since none of these tests pass --js/--class/
--element, which are the only flags that require it.
"""

import argparse
import subprocess
import unittest
from unittest.mock import patch

from drift import paths
from drift.cli import cmd_top
from drift.cli.cmd_top import _cmd_screenshot
from drift.db import entities as entities_db
from drift.db import variants as variants_db

from tests.testutil import DriftDBTestCase


def _args(**overrides) -> argparse.Namespace:
    base = dict(
        type=None, id=None, variant_id=None, width=1280, height=800,
        js=None, classes=[], element=None, route=None,
    )
    base.update(overrides)
    return argparse.Namespace(**base)


def _write_design_file(name: str) -> None:
    paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)
    (paths.DESIGN_DIR / name).write_text("<html><body>ok</body></html>", encoding="utf-8")


def _fake_run_chrome_success(url, out, width, height, extra=None, timeout=30):
    out.write_bytes(b"fake-png")
    return subprocess.CompletedProcess([], returncode=0, stdout="", stderr="")


class _NoRunningServerTestCase(DriftDBTestCase):
    """Pins _running_server_info to None so no test reads the real
    ~/.drift/server.json (CLAUDE.md: dev tests must not touch ~/.drift)."""

    def setUp(self):
        super().setUp()
        server_patch = patch.object(cmd_top, "_running_server_info", return_value=None)
        server_patch.start()
        self.addCleanup(server_patch.stop)


class PlainVariantIdTests(_NoRunningServerTestCase):
    def setUp(self):
        super().setUp()
        _write_design_file("screen-a.html")
        _write_design_file("comp-a.html")
        screen = entities_db.create_entity("screen", "Screen One")
        self.screen_id = screen["id"]
        self.screen_variant = variants_db.create_variant("screen", screen["id"], "screen-a.html")
        component = entities_db.create_entity("component", "Component One")
        self.component_variant = variants_db.create_variant("component", component["id"], "comp-a.html")

    def test_ids_are_distinct_across_types(self):
        self.assertNotEqual(self.screen_variant["id"], self.component_variant["id"])

    def test_plain_id_captures_and_records_on_that_variant(self):
        with patch.object(cmd_top, "find_chrome", return_value="/usr/bin/fake-chrome"), \
             patch.object(cmd_top, "run_chrome", _fake_run_chrome_success):
            result = _cmd_screenshot(_args(variant_id=self.component_variant["id"]))
        self.assertEqual(result["kind"], "lines")
        stored = variants_db.get_variant(self.component_variant["id"])["screenshot"]
        self.assertEqual(stored, result["data"]["path"].rsplit("/", 1)[-1])
        self.assertEqual(stored, f"variant_{self.component_variant['id']}.png")

    def test_variant_id_with_type_or_id_is_refused(self):
        for extra in ({"type": "screen"}, {"id": self.screen_id}):
            result = _cmd_screenshot(_args(variant_id=self.screen_variant["id"], **extra))
            self.assertEqual(result["kind"], "error")
            self.assertIn("takes no --type/--id", result["text"])


class NotFoundVariantIdTests(_NoRunningServerTestCase):
    """No variants exist at all in this fixture — id 999 is not found."""

    def test_not_found(self):
        result = _cmd_screenshot(_args(variant_id=999))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: variant #999 not found.")


if __name__ == "__main__":
    unittest.main()

"""
tests/test_cmd_screenshot_variant_id.py — coverage for batch 2 item 5:
`drift screenshot --variant-id N` no longer requiring --type up front
(drift/cli/cmd_top.py's _cmd_screenshot).

Variant ids are per-entity-type AUTOINCREMENT (screen_variants,
component_variants, flow_variants each start their own counter at 1), so the
first variant created on a screen and the first variant created on a
component both get id=1 — a real, naturally-occurring collision this test
suite exploits deliberately to exercise the ambiguous-id path, rather than
needing to contrive one.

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


class VariantIdAmbiguityFixture(_NoRunningServerTestCase):
    """Builds the id-1-in-both-tables collision plus a second, unambiguous
    screen variant (id 2, since screen_variants' counter keeps advancing)."""

    def setUp(self):
        super().setUp()
        _write_design_file("screen-a.html")
        _write_design_file("screen-b.html")
        _write_design_file("comp-a.html")

        screen1 = entities_db.create_entity("screen", "Screen One")
        self.screen1_variant1 = variants_db.create_variant("screen", screen1["id"], "screen-a.html")  # id 1
        screen2 = entities_db.create_entity("screen", "Screen Two")
        self.screen2_variant2 = variants_db.create_variant("screen", screen2["id"], "screen-b.html")  # id 2
        self.screen2_id = screen2["id"]

        component1 = entities_db.create_entity("component", "Component One")
        self.component1_variant1 = variants_db.create_variant("component", component1["id"], "comp-a.html")  # id 1

        assert self.screen1_variant1["id"] == 1
        assert self.component1_variant1["id"] == 1
        assert self.screen2_variant2["id"] == 2


class AmbiguousVariantIdTests(VariantIdAmbiguityFixture):
    def test_ambiguous_id_without_type_is_an_error_listing_both_types(self):
        result = _cmd_screenshot(_args(variant_id=1))
        self.assertEqual(result["kind"], "error")
        self.assertIn("variant #1 exists as", result["text"])
        self.assertIn("screen", result["text"])
        self.assertIn("component", result["text"])
        self.assertIn("--type", result["text"])

    def test_ambiguous_id_error_json_includes_types_list(self):
        result = _cmd_screenshot(_args(variant_id=1))
        self.assertEqual(result["data"]["types"], ["screen", "component"])

    def test_ambiguous_id_resolved_with_explicit_type(self):
        # --type disambiguates exactly as before the refactor.
        with patch.object(cmd_top, "find_chrome", return_value="/usr/bin/fake-chrome"), \
             patch.object(cmd_top, "run_chrome", _fake_run_chrome_success):
            result = _cmd_screenshot(_args(variant_id=1, type="component"))
        self.assertEqual(result["kind"], "lines")
        self.assertEqual(result["data"]["path"].endswith(".png"), True)


class UniqueVariantIdTests(VariantIdAmbiguityFixture):
    def test_unique_id_without_type_captures_and_records_on_the_right_type(self):
        # id 2 only exists under screen_variants -> must resolve without
        # --type, capture, and record the screenshot on the SCREEN variant,
        # not silently on some other type.
        with patch.object(cmd_top, "find_chrome", return_value="/usr/bin/fake-chrome"), \
             patch.object(cmd_top, "run_chrome", _fake_run_chrome_success):
            result = _cmd_screenshot(_args(variant_id=2))

        self.assertEqual(result["kind"], "lines")
        updated_screen = entities_db.get_entity("screen", self.screen2_id)
        variant = next(v for v in updated_screen["variants"] if v["id"] == 2)
        self.assertEqual(variant["screenshot"], result["data"]["path"].rsplit("/", 1)[-1])

    def test_unique_id_with_explicit_matching_type_still_works(self):
        with patch.object(cmd_top, "find_chrome", return_value="/usr/bin/fake-chrome"), \
             patch.object(cmd_top, "run_chrome", _fake_run_chrome_success):
            result = _cmd_screenshot(_args(variant_id=2, type="screen"))
        self.assertEqual(result["kind"], "lines")

    def test_wrong_explicit_type_for_a_unique_id_is_not_found(self):
        # id 2 exists only as a screen variant -> asking for it under
        # --type component must be a clean "not found", not a silent match
        # against the wrong table.
        result = _cmd_screenshot(_args(variant_id=2, type="component"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: component variant #2 not found.")


class NotFoundVariantIdTests(_NoRunningServerTestCase):
    """No entities/variants exist at all in this fixture — id 999 is not
    found under any type, with or without --type."""

    def test_not_found_without_type(self):
        result = _cmd_screenshot(_args(variant_id=999))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: variant #999 not found.")

    def test_not_found_with_type(self):
        result = _cmd_screenshot(_args(variant_id=999, type="flow"))
        self.assertEqual(result["kind"], "error")
        self.assertEqual(result["text"], "Error: flow variant #999 not found.")


if __name__ == "__main__":
    unittest.main()

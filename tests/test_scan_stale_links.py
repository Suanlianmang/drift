"""
tests/test_scan_stale_links.py — the stale-link fix from commit 289b6a4
("fix: clear stale scanned component_usage rows on rescan").

Before that fix, removing a `rel="drift-component"` include from a screen
file and rescanning left a phantom scanned component_usage row behind
forever, because run_scan only ever INSERTed new scanned links and never
cleared old ones for files it was about to rescan. The fix added
entities_db.clear_scanned_usage_for_file(), called from run_scan()
alongside the existing elements_db.clear_usage_for_file() before each file's
occurrences are re-derived.

These tests exercise the real scan pipeline end to end (real files under a
scratch .drift/design/, real DB) rather than mocking scan_html, since the
bug was specifically about orchestration in run_scan(), not about parsing.
"""

import unittest

from drift import paths
from drift.cli.cmd_quality import run_scan
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import variants as variants_db

from tests.testutil import DriftDBTestCase


def _write_design_file(name: str, content: str) -> None:
    (paths.DESIGN_DIR / name).write_text(content, encoding="utf-8")


def _component_usage_rows(component_id: int, screen_id: int) -> list[tuple]:
    from drift.db import get_db

    conn = get_db(None)
    rows = conn.execute(
        "SELECT origin, file FROM component_usage WHERE component_id = ? AND screen_id = ? ORDER BY origin",
        (component_id, screen_id),
    ).fetchall()
    conn.close()
    return [(r["origin"], r["file"]) for r in rows]


class ScanRebuildsComponentUsageTests(DriftDBTestCase):
    def _make_screen_and_component(self):
        # _all_variant_hosts() (cmd_quality.py) reads every variant's file
        # regardless of which one is "selected", so a plain create_variant
        # is enough to make run_scan treat these files as belonging to
        # this screen/component — no select_variant needed.
        from drift.db import variants as variants_db

        screen = entities_db.create_entity("screen", "Home")
        variants_db.create_variant("screen", screen["id"], "screen.html", label="v1")

        component = entities_db.create_entity("component", "Button")
        # The component's own variant file is what run_scan matches an
        # include href against (_rebuild_scanned_component_usage), so it
        # must equal the href used in the screen markup below.
        variants_db.create_variant("component", component["id"], "button.html", label="v1")

        return screen, component

    def test_removing_the_include_and_rescanning_deletes_the_scanned_row(self):
        screen, component = self._make_screen_and_component()

        _write_design_file(
            "screen.html",
            '<html><head><link rel="drift-component" href="button.html"></head><body></body></html>',
        )
        _write_design_file("button.html", "<html><body>a button</body></html>")

        # A manual link recorded independently of scanning (e.g. the user
        # linked it by hand via `drift components link`) — must never be
        # touched by the scanner's cleanup, only the 'scanned' origin rows.
        entities_db.link_component_screen(component["id"], screen["id"])

        summary = run_scan()
        self.assertEqual(summary["scanned"], 2)

        rows = _component_usage_rows(component["id"], screen["id"])
        self.assertEqual(rows, [("manual", ""), ("scanned", "screen.html")])

        # Now remove the include and rescan.
        _write_design_file(
            "screen.html", "<html><head></head><body>no include anymore</body></html>"
        )
        summary = run_scan(force=True)
        self.assertEqual(summary["scanned"], 2)

        rows = _component_usage_rows(component["id"], screen["id"])
        # The stale 'scanned' row must be gone; the manual link survives.
        self.assertEqual(rows, [("manual", "")])

    def test_manual_link_survives_a_rescan_even_when_never_included(self):
        # A manual link with no corresponding markup include at all (the
        # scanner never had a reason to create a 'scanned' row for it) must
        # be completely unaffected by any number of rescans.
        screen, component = self._make_screen_and_component()
        _write_design_file("screen.html", "<html><body>nothing</body></html>")
        _write_design_file("button.html", "<html><body>a button</body></html>")

        entities_db.link_component_screen(component["id"], screen["id"])
        run_scan()
        run_scan(force=True)

        rows = _component_usage_rows(component["id"], screen["id"])
        self.assertEqual(rows, [("manual", "")])


class ClearScannedUsageForFileTests(DriftDBTestCase):
    def test_deletes_only_scanned_rows_for_the_given_file(self):
        screen = entities_db.create_entity("screen", "Home")
        component = entities_db.create_entity("component", "Button")
        entities_db.link_component_screen(component["id"], screen["id"])  # origin='manual'

        from drift.db import get_db

        conn = get_db(None)
        conn.execute(
            "INSERT INTO component_usage (component_id, screen_id, origin, file) VALUES (?, ?, 'scanned', ?)",
            (component["id"], screen["id"], "screen.html"),
        )
        conn.commit()
        conn.close()

        entities_db.clear_scanned_usage_for_file("screen.html")

        rows = _component_usage_rows(component["id"], screen["id"])
        self.assertEqual(rows, [("manual", "")])

    def test_only_touches_rows_matching_the_given_file_name(self):
        screen = entities_db.create_entity("screen", "Home")
        component = entities_db.create_entity("component", "Button")

        from drift.db import get_db

        conn = get_db(None)
        conn.execute(
            "INSERT INTO component_usage (component_id, screen_id, origin, file) VALUES (?, ?, 'scanned', ?)",
            (component["id"], screen["id"], "other-screen.html"),
        )
        conn.commit()
        conn.close()

        entities_db.clear_scanned_usage_for_file("screen.html")

        rows = _component_usage_rows(component["id"], screen["id"])
        self.assertEqual(rows, [("scanned", "other-screen.html")])

    def test_empty_file_name_raises(self):
        with self.assertRaises(AssertionError):
            entities_db.clear_scanned_usage_for_file("")

    def test_none_file_name_raises(self):
        with self.assertRaises(AssertionError):
            entities_db.clear_scanned_usage_for_file(None)

    def test_whitespace_only_file_name_raises(self):
        with self.assertRaises(AssertionError):
            entities_db.clear_scanned_usage_for_file("   ")


class RunScanBoundaryTests(DriftDBTestCase):
    def test_missing_design_dir_returns_zero_summary_without_error(self):
        import shutil

        shutil.rmtree(paths.DESIGN_DIR)
        summary = run_scan()
        self.assertEqual(summary, {"scanned": 0, "skipped": 0, "elements_seen": 0})

    def test_empty_design_dir_returns_zero_summary(self):
        summary = run_scan()
        self.assertEqual(summary, {"scanned": 0, "skipped": 0, "elements_seen": 0})

    def test_unchanged_file_is_skipped_on_second_scan(self):
        _write_design_file("a.html", '<div data-drift="x/one"></div>')
        first = run_scan()
        self.assertEqual(first, {"scanned": 1, "skipped": 0, "elements_seen": 1})

        second = run_scan()
        self.assertEqual(second, {"scanned": 0, "skipped": 1, "elements_seen": 0})

    def test_changed_file_is_rescanned_without_force(self):
        _write_design_file("a.html", '<div data-drift="x/one"></div>')
        run_scan()

        # Different size -> stat().st_size differs -> cache miss even
        # without --force.
        _write_design_file("a.html", '<div data-drift="x/one"></div><div data-drift="y/two"></div>')
        summary = run_scan()
        self.assertEqual(summary["scanned"], 1)
        self.assertEqual(summary["skipped"], 0)

    def test_force_rescans_even_an_unchanged_file(self):
        _write_design_file("a.html", '<div data-drift="x/one"></div>')
        run_scan()
        summary = run_scan(force=True)
        self.assertEqual(summary, {"scanned": 1, "skipped": 0, "elements_seen": 1})

    def test_data_drift_key_outside_safe_charset_is_skipped_not_fatal(self):
        # role/variant must match db/elements.py's _RE_KEY_PART; an
        # uppercase or otherwise invalid identity should be silently
        # skipped by run_scan (it catches ValueError per-occurrence) rather
        # than aborting the whole file's scan.
        _write_design_file(
            "a.html",
            '<div data-drift="Bad/Role"></div><div data-drift="ok/role"></div>',
        )
        summary = run_scan()
        self.assertEqual(summary["scanned"], 1)
        self.assertEqual(summary["elements_seen"], 1)


class RunScanScriptDerivedElementUsageTests(DriftDBTestCase):
    """run_scan's element_usage bookkeeping must treat a script-derived
    data-drift occurrence exactly like a markup one: run_scan iterates
    scan_html(text).elements without distinguishing occurrence.in_script at
    all, so a screen whose ONLY element identity is applied via
    setAttribute (no data-drift attribute anywhere in the markup itself)
    must still get a real element_usage row after scanning — this is the
    STEP 2 x STEP-3-adjacent integration point the plan's "Done criteria"
    calls out for todo-columns.html.
    """

    def test_script_only_setattribute_element_gets_an_element_usage_row(self):
        screen = entities_db.create_entity("screen", "Home")
        variants_db.create_variant("screen", screen["id"], "screen.html", label="v1")
        _write_design_file(
            "screen.html",
            '<html><body><script>'
            'document.getElementById("card").setAttribute("data-drift", "surface/card");'
            '</script></body></html>',
        )

        summary = run_scan()
        self.assertEqual(summary["scanned"], 1)
        self.assertEqual(summary["elements_seen"], 1)

        element = elements_db.get_element_by_key("surface/card")
        self.assertIsNotNone(element)
        usage = elements_db.list_usage(element["id"])
        self.assertEqual(
            [(u["host_type"], u["host_id"], u["file"]) for u in usage],
            [("screen", screen["id"], "screen.html")],
        )

    def test_rescanning_after_removing_the_script_clears_the_usage_row(self):
        # Mirrors the markup-based stale-link tests above: element_usage is
        # cleared and rebuilt per file on every scan, so removing the
        # setAttribute call and rescanning must leave no stale usage row
        # behind for that element.
        screen = entities_db.create_entity("screen", "Home")
        variants_db.create_variant("screen", screen["id"], "screen.html", label="v1")
        _write_design_file(
            "screen.html", '<script>el.setAttribute("data-drift", "surface/card");</script>'
        )
        run_scan()
        element = elements_db.get_element_by_key("surface/card")
        self.assertEqual(len(elements_db.list_usage(element["id"])), 1)

        _write_design_file("screen.html", "<html><body>no script anymore</body></html>")
        run_scan(force=True)
        self.assertEqual(elements_db.list_usage(element["id"]), [])


if __name__ == "__main__":
    unittest.main()

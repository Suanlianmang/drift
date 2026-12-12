"""
tests/test_list_order.py — saved grid order for list boards.

Covers drift/db/entities.py set_list_order + list_entities ordering, the v7
`list_order` migration, and board/layout.js gridSlotAt (run in headless
Chromium via tests/js/grid_slot_harness.html, same server pattern as
tests/test_board_push.py). The HTTP layer is covered in test_end_to_end.py.
"""

import http.server
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

from drift import paths
from drift.db import entities, init_db, migrate

UI = Path(__file__).resolve().parent.parent / "drift" / "ui"
HARNESS_DIR = Path(__file__).resolve().parent / "js"
TYPES = ("screen", "component", "flow")
TABLES = {"screen": "screens", "component": "components", "flow": "flows"}


class DbCase(unittest.TestCase):
    """Fresh DB in a temp project dir per test; never touches ~/.drift."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        paths.configure(self.root)
        init_db()
        self.db = paths.DB_PATH

    def make(self, etype, *names):
        return [entities.create_entity(etype, n)["id"] for n in names]

    def order(self, etype):
        return [e["id"] for e in entities.list_entities(etype)]

    def raw_sort_orders(self, etype):
        conn = sqlite3.connect(self.db)
        try:
            return dict(conn.execute(f"SELECT id, sort_order FROM {TABLES[etype]}").fetchall())
        finally:
            conn.close()


class SetListOrder(DbCase):
    def test_happy_path_each_type(self):
        # Reversing the creation order must be reflected by list_entities for every type.
        for etype in TYPES:
            with self.subTest(etype=etype):
                ids = self.make(etype, "a", "b", "c")
                new = list(reversed(ids))
                entities.set_list_order(etype, new)
                self.assertEqual(self.order(etype), new)

    def test_single_entity(self):
        # n=1 boundary: the only valid permutation is itself.
        (a,) = self.make("screen", "a")
        entities.set_list_order("screen", [a])
        self.assertEqual(self.order("screen"), [a])
        self.assertEqual(self.raw_sort_orders("screen"), {a: 0})

    def test_sort_order_is_position(self):
        # sort_order stored as 0..n-1 in given order.
        a, b, c = self.make("flow", "a", "b", "c")
        entities.set_list_order("flow", [c, a, b])
        self.assertEqual(self.raw_sort_orders("flow"), {c: 0, a: 1, b: 2})

    def test_reorder_twice_last_wins(self):
        # Second call fully replaces the first, no leftover state.
        a, b, c = self.make("screen", "a", "b", "c")
        entities.set_list_order("screen", [c, b, a])
        entities.set_list_order("screen", [b, c, a])
        self.assertEqual(self.order("screen"), [b, c, a])

    def test_types_independent(self):
        # Ordering screens must not touch components/flows' sort_order or order, even with
        # colliding ids (each table starts its ids at 1).
        s = self.make("screen", "s1", "s2", "s3")
        c = self.make("component", "c1", "c2", "c3")
        f = self.make("flow", "f1", "f2", "f3")
        entities.set_list_order("screen", list(reversed(s)))
        self.assertEqual(self.order("screen"), list(reversed(s)))
        self.assertEqual(self.order("component"), c)
        self.assertEqual(self.order("flow"), f)
        self.assertEqual(set(self.raw_sort_orders("component").values()), {None})
        self.assertEqual(set(self.raw_sort_orders("flow").values()), {None})

    def test_does_not_change_other_columns(self):
        # Only sort_order is written; updated_at/name/status stay.
        (a, b) = self.make("screen", "a", "b")
        before = {e["id"]: (e["name"], e["status"], e["updated_at"]) for e in entities.list_entities("screen")}
        entities.set_list_order("screen", [b, a])
        after = {e["id"]: (e["name"], e["status"], e["updated_at"]) for e in entities.list_entities("screen")}
        self.assertEqual(before, after)

    def test_empty_list_with_no_entities_is_ok(self):
        # Zero entities: [] is exactly the (empty) permutation. No-op, no error.
        entities.set_list_order("screen", [])
        self.assertEqual(self.order("screen"), [])

    # --- invalid input: each must raise ValueError and leave the DB untouched ---

    def assert_rejected(self, etype, bad, exc=ValueError):
        before = self.raw_sort_orders(etype)
        order_before = self.order(etype)
        with self.assertRaises(exc):
            entities.set_list_order(etype, bad)
        self.assertEqual(self.raw_sort_orders(etype), before, "failed call must not write")
        self.assertEqual(self.order(etype), order_before)

    def test_rejects_missing_id(self):
        a, b, c = self.make("screen", "a", "b", "c")
        self.assert_rejected("screen", [a, b])

    def test_rejects_extra_unknown_id(self):
        a, b = self.make("screen", "a", "b")
        self.assert_rejected("screen", [a, b, b + 100])

    def test_rejects_wrong_id_same_count(self):
        # Right length, one id replaced by an unknown one.
        a, b = self.make("screen", "a", "b")
        self.assert_rejected("screen", [a, b + 100])

    def test_rejects_duplicate(self):
        # [a, a, c] has the right length but is not a permutation.
        a, b, c = self.make("screen", "a", "b", "c")
        self.assert_rejected("screen", [a, a, c])

    def test_rejects_duplicate_with_all_ids(self):
        # All ids present plus a repeat: longer than the set.
        a, b = self.make("screen", "a", "b")
        self.assert_rejected("screen", [a, b, a])

    def test_rejects_id_of_another_type(self):
        # Component ids look valid numerically but belong to another table. Make the
        # component have an id the screens table lacks.
        self.make("screen", "s1")
        self.make("component", "c1", "c2")
        comps = self.order("component")
        self.assert_rejected("screen", [comps[1]])

    def test_rejects_empty_when_entities_exist(self):
        self.make("screen", "a")
        self.assert_rejected("screen", [])

    def test_rejects_non_int_ids(self):
        a, b = self.make("screen", "a", "b")
        self.assert_rejected("screen", [a, str(b)])
        self.assert_rejected("screen", [a, float(b)])
        self.assert_rejected("screen", [a, None])

    def test_rejects_bool_ids(self):
        # True == 1 in Python; must not be accepted as id 1.
        self.make("screen", "a")
        self.assert_rejected("screen", [True])

    @unittest.skipUnless(__debug__, "contract asserts are stripped under -O")
    def test_rejects_non_list(self):
        # Non-list is a programmer error (assert), not a ValueError. (assert is stripped under -O.)
        self.make("screen", "a")
        with self.assertRaises(AssertionError):
            entities.set_list_order("screen", (1,))

    @unittest.skipUnless(__debug__, "contract asserts are stripped under -O")
    def test_rejects_bad_entity_type(self):
        with self.assertRaises(AssertionError):
            entities.set_list_order("widget", [])

    def test_failed_call_keeps_previous_saved_order(self):
        # A good order exists, then a bad call: the saved order must survive (rollback / no write).
        a, b, c = self.make("screen", "a", "b", "c")
        entities.set_list_order("screen", [c, a, b])
        self.assert_rejected("screen", [a, b])
        self.assertEqual(self.order("screen"), [c, a, b])

    def test_rollback_on_mid_transaction_error(self):
        # Fault injection: a trigger makes the UPDATE of the 3rd row fail, after earlier
        # rows were already updated in the same transaction. The whole call must roll back,
        # the error must propagate, and no partial order may be visible.
        a, b, c = self.make("screen", "a", "b", "c")
        entities.set_list_order("screen", [a, b, c])
        conn = sqlite3.connect(self.db)
        conn.execute(
            f"CREATE TRIGGER boom BEFORE UPDATE OF sort_order ON screens WHEN NEW.sort_order = 2 "
            f"BEGIN SELECT RAISE(ABORT, 'boom'); END"
        )
        conn.commit()
        conn.close()
        before = self.raw_sort_orders("screen")
        with self.assertRaises(sqlite3.Error):
            entities.set_list_order("screen", [c, b, a])
        self.assertEqual(self.raw_sort_orders("screen"), before)
        self.assertEqual(self.order("screen"), [a, b, c])
        # connection released: a write afterwards works once the fault is gone
        conn = sqlite3.connect(self.db)
        conn.execute("DROP TRIGGER boom")
        conn.commit()
        conn.close()
        entities.set_list_order("screen", [c, b, a])
        self.assertEqual(self.order("screen"), [c, b, a])


class ListOrdering(DbCase):
    def test_new_entity_after_ordering_appends_last(self):
        # NULL sort_order sorts after every placed entity, regardless of id.
        a, b, c = self.make("screen", "a", "b", "c")
        entities.set_list_order("screen", [c, b, a])
        (d,) = self.make("screen", "d")
        self.assertEqual(self.order("screen"), [c, b, a, d])

    def test_several_new_entities_append_in_creation_order(self):
        a, b = self.make("screen", "a", "b")
        entities.set_list_order("screen", [b, a])
        d, e = self.make("screen", "d", "e")
        self.assertEqual(self.order("screen"), [b, a, d, e])

    def test_unordered_falls_back_to_created_at_then_id(self):
        # All NULL: created_at decides; ties (same created_at) broken by id. Set created_at
        # explicitly so the test is independent of the clock.
        a, b, c, d = self.make("component", "a", "b", "c", "d")
        conn = sqlite3.connect(self.db)
        stamps = {a: "2024-01-02 00:00:00", b: "2024-01-01 00:00:00", c: "2024-01-02 00:00:00", d: "2024-01-01 00:00:00"}
        for i, ts in stamps.items():
            conn.execute("UPDATE components SET created_at = ? WHERE id = ?", (ts, i))
        conn.commit()
        conn.close()
        self.assertEqual(self.order("component"), [b, d, a, c])

    def test_equal_sort_order_falls_back_to_created_at_then_id(self):
        # Equal non-NULL sort_order (should not happen via the API, but stay deterministic).
        a, b, c = self.make("flow", "a", "b", "c")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE flows SET sort_order = 5")
        conn.execute("UPDATE flows SET created_at = '2024-01-01 00:00:00' WHERE id = ?", (c,))
        conn.execute("UPDATE flows SET created_at = '2024-01-02 00:00:00' WHERE id IN (?, ?)", (a, b))
        conn.commit()
        conn.close()
        self.assertEqual(self.order("flow"), [c, a, b])

    def test_sort_order_beats_created_at(self):
        # An entity created later but placed first comes first.
        a, b = self.make("screen", "a", "b")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE screens SET created_at = '2020-01-01 00:00:00' WHERE id = ?", (a,))
        conn.commit()
        conn.close()
        entities.set_list_order("screen", [b, a])
        self.assertEqual(self.order("screen"), [b, a])

    def test_zero_is_a_real_position_not_null(self):
        # sort_order 0 must sort before NULL (guards a falsy-zero style bug).
        a, b = self.make("screen", "a", "b")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE screens SET sort_order = 0 WHERE id = ?", (b,))
        conn.commit()
        conn.close()
        self.assertEqual(self.order("screen"), [b, a])

    def test_deleted_entity_leaves_valid_order(self):
        # After a delete, the remaining ids are the new exact permutation and keep relative order.
        a, b, c = self.make("screen", "a", "b", "c")
        entities.set_list_order("screen", [c, a, b])
        conn = sqlite3.connect(self.db)
        conn.execute("DELETE FROM screens WHERE id = ?", (a,))
        conn.commit()
        conn.close()
        self.assertEqual(self.order("screen"), [c, b])
        entities.set_list_order("screen", [b, c])
        self.assertEqual(self.order("screen"), [b, c])
        # the deleted id is no longer accepted
        with self.assertRaises(ValueError):
            entities.set_list_order("screen", [a, b, c])


class ListOrderMigration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name).resolve() / "design.db"

    def build_v6(self):
        # A genuine v6 DB: run the real steps 1..6 on an empty file.
        sqlite3.connect(self.db).close()
        migrate.upgrade(self.db, migrate.MIGRATIONS[:6])
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(migrate.read_version(conn), 6)
            for t in TABLES.values():
                cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
                self.assertNotIn("sort_order", cols)
            for t, n in (("screens", 3), ("components", 2), ("flows", 2)):
                for i in range(n):
                    conn.execute(f"INSERT INTO {t} (name, created_at) VALUES (?, ?)",
                                 (f"{t}{i}", f"2024-01-0{3 - i} 00:00:00"))
            conn.commit()
        finally:
            conn.close()

    def rows(self, t, col="sort_order"):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(f"SELECT id, name, {col} FROM {t} ORDER BY created_at, id").fetchall()
        finally:
            conn.close()

    def test_latest_is_at_least_7_and_step_named(self):
        self.assertGreaterEqual(migrate.LATEST, 7)
        self.assertEqual(migrate.MIGRATIONS[6].name, "list_order")

    def test_v6_to_latest_adds_column_nulls_and_keeps_order(self):
        self.build_v6()
        before = {t: self.rows(t, "NULL") for t in TABLES.values()}  # v6 has no sort_order yet
        result = migrate.upgrade(self.db)
        self.assertEqual((result.old_version, result.new_version), (6, migrate.LATEST))
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(migrate.read_version(conn), migrate.LATEST)
            for t in TABLES.values():
                info = {r[1]: r for r in conn.execute(f"PRAGMA table_info({t})")}
                self.assertIn("sort_order", info, t)
                self.assertEqual(info["sort_order"][2].upper(), "INTEGER")
                self.assertEqual(info["sort_order"][3], 0, "nullable")
        finally:
            conn.close()
        for t in TABLES.values():
            after = self.rows(t)
            self.assertTrue(after, t)
            self.assertEqual([r[:2] for r in after], [r[:2] for r in before[t]], "rows preserved")
            self.assertTrue(all(r[2] is None for r in after), "existing rows NULL")
        # list order unchanged: created_at, id (rows were inserted newest-first by id)
        paths.configure(self.db.parent)
        names = [e["name"] for e in entities.list_entities("screen", db_path=self.db)]
        self.assertEqual(names, [r[1] for r in before["screens"]])

    def test_migrated_db_accepts_set_list_order(self):
        self.build_v6()
        migrate.upgrade(self.db)
        ids = [e["id"] for e in entities.list_entities("flow", db_path=self.db)]
        entities.set_list_order("flow", list(reversed(ids)), db_path=self.db)
        self.assertEqual([e["id"] for e in entities.list_entities("flow", db_path=self.db)], list(reversed(ids)))

    def test_upgrade_is_idempotent(self):
        # Second run is a no-op (would raise "duplicate column" if step 7 ran twice).
        self.build_v6()
        migrate.upgrade(self.db)
        self.assertIsNone(migrate.upgrade(self.db))

    def test_fresh_db_schema_matches_migrated(self):
        # schema.sql (fresh) and migration path must give the same sort_order column.
        self.build_v6()
        migrate.upgrade(self.db)
        fresh = self.db.parent / "fresh.db"
        conn = sqlite3.connect(fresh, isolation_level=None)
        migrate.create_fresh(conn)
        conn.close()

        def cols(path):
            c = sqlite3.connect(path)
            try:
                return {t: [(r[1], r[2].upper(), r[3], r[4]) for r in c.execute(f"PRAGMA table_info({t})") if r[1] == "sort_order"]
                        for t in TABLES.values()}
            finally:
                c.close()

        self.assertEqual(cols(self.db), cols(fresh))
        self.assertTrue(all(len(v) == 1 for v in cols(fresh).values()))


class GridSlotAt(unittest.TestCase):
    """gridSlotAt in headless Chromium (pure ES module, no DOM use)."""

    @classmethod
    def setUpClass(cls):
        ui, harness = UI, HARNESS_DIR

        class H(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                path = path.split("?")[0]
                if path.startswith("/ui/"):
                    return str(ui / path[len("/ui/"):])
                return str(harness / path.lstrip("/"))

            def log_message(self, *a):
                pass

        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()
        cls.tab = cls.browser.new_page()
        cls.tab.goto(f"http://127.0.0.1:{cls.srv.server_address[1]}/grid_slot_harness.html")
        cls.tab.wait_for_function("document.getElementById('result').textContent === 'ready'", timeout=30000)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.srv.shutdown()
        cls.srv.server_close()

    def slot(self, x, y, n, opts=None):
        return self.tab.evaluate("([x, y, n, o]) => L.gridSlotAt(x, y, n, o ?? undefined)", [x, y, n, opts])

    def layout(self, n, opts=None):
        return self.tab.evaluate("([n, o]) => L.gridLayout(n, o ?? undefined)", [n, opts])

    def center(self, r):
        return (r["x0"] + r["x1"]) / 2, (r["y0"] + r["y1"]) / 2

    def test_center_of_every_slot_maps_to_itself(self):
        # Consistency with gridLayout for many n (full/partial rows, n<cols, n=1) and
        # for default and custom geometry.
        for opts in (None, {"cols": 3, "w": 100, "h": 50, "gapX": 10, "gapY": 30}, {"cols": 1}):
            for n in (1, 2, 3, 4, 5, 7, 8, 9, 13):
                for i, r in enumerate(self.layout(n, opts)):
                    cx, cy = self.center(r)
                    self.assertEqual(self.slot(cx, cy, n, opts), i, f"n={n} i={i} opts={opts}")

    def test_all_corners_of_tile_map_to_its_slot(self):
        # Tile rect corners (inside the tile) stay on the tile's own slot.
        for i, r in enumerate(self.layout(8)):
            for x, y in ((r["x0"] + 1, r["y0"] + 1), (r["x1"] - 1, r["y1"] - 1)):
                self.assertEqual(self.slot(x, y, 8), i)

    def test_gap_points_go_to_nearest_slot(self):
        # Default geometry: w=320 gapX=80 -> pitch 400; h=200 gapY=120 -> pitch 320.
        # Horizontal gap between col0 (x 0..320) and col1 (400..720): midpoint x=360.
        self.assertEqual(self.slot(350, 100, 8), 0)   # closer to col 0's edge side
        self.assertEqual(self.slot(370, 100, 8), 1)
        # Vertical gap between row0 (y 0..200) and row1 (320..520): midpoint y=260.
        self.assertEqual(self.slot(100, 250, 8), 0)
        self.assertEqual(self.slot(100, 270, 8), 4)
        # Gap crossing: between slots 0,1,4,5
        self.assertEqual(self.slot(370, 270, 8), 5)
        self.assertEqual(self.slot(350, 250, 8), 0)

    def test_boundary_just_before_and_after_midpoint(self):
        # Exact column midpoint x=360 belongs to the next column (floor); +-epsilon check.
        self.assertEqual(self.slot(359.999, 100, 8), 0)
        self.assertEqual(self.slot(360, 100, 8), 1)
        self.assertEqual(self.slot(100, 259.999, 8), 0)
        self.assertEqual(self.slot(100, 260, 8), 4)

    def test_far_outside_clamps(self):
        n = 8  # 2 full rows of 4
        self.assertEqual(self.slot(-5000, -5000, n), 0)
        self.assertEqual(self.slot(-1, -1, n), 0)
        self.assertEqual(self.slot(1e9, 1e9, n), n - 1)
        self.assertEqual(self.slot(1e9, -1e9, n), 3)   # top right
        self.assertEqual(self.slot(-1e9, 1e9, n), 4)   # bottom left
        self.assertEqual(self.slot(5000, 100, n), 3)   # beyond last col, row 0
        self.assertEqual(self.slot(100, 5000, n), 4)   # below last row, col 0

    def test_partial_last_row(self):
        # n=5, cols=4: row 1 holds only slot 4 (col 0). Anything under cols 1..3 of row 1
        # has no tile there and clamps to the last tile, 4.
        for x in (0, 400, 800, 1200, 1500):
            self.assertEqual(self.slot(x + 160, 320 + 100, 5), 4, f"x={x}")
        self.assertEqual(self.slot(1200 + 160, 100, 5), 3)  # row 0 untouched
        self.assertEqual(self.slot(1200 + 160, 5000, 5), 4)

    def test_n_less_than_cols(self):
        # n=2, cols=4: a point in col 3 clamps to 1; never returns >= n.
        self.assertEqual(self.slot(1200 + 160, 100, 2), 1)
        self.assertEqual(self.slot(1e9, 1e9, 2), 1)
        self.assertEqual(self.slot(-1e9, 1e9, 2), 0)

    def test_n_one_always_zero(self):
        for x, y in ((0, 0), (160, 100), (-1e6, 1e6), (1e6, -1e6), (1e6, 1e6), (500, 400)):
            self.assertEqual(self.slot(x, y, 1), 0)

    def test_result_always_in_range(self):
        # Sweep a coarse lattice incl. far points for several n: result is an int in [0, n-1].
        for n in (1, 3, 4, 5, 9, 10):
            for x in range(-1000, 3000, 190):
                for y in range(-1000, 3000, 170):
                    s = self.slot(x, y, n)
                    self.assertTrue(isinstance(s, int) and 0 <= s <= n - 1, f"{x},{y},{n} -> {s}")

    def test_custom_cols(self):
        opts = {"cols": 2}
        self.assertEqual(self.slot(400 + 160, 100, 6, opts), 1)
        self.assertEqual(self.slot(160, 320 + 100, 6, opts), 2)
        self.assertEqual(self.slot(1e9, 1e9, 6, opts), 5)

    def test_invalid_args_throw(self):
        # n must be a positive integer; x,y finite. Errors surface as exceptions.
        from playwright.sync_api import Error
        for args in ([0, 0, 0], [0, 0, -1], [0, 0, 1.5], [float("nan"), 0, 3], [0, float("inf"), 3]):
            with self.subTest(args=args), self.assertRaises(Error):
                self.tab.evaluate("([x, y, n]) => L.gridSlotAt(x, y, n)", args)


if __name__ == "__main__":
    unittest.main()

"""
db/migrate.py — schema versioning (PRAGMA user_version) and safe upgrades.

drift/data/schema.sql is the latest full schema and builds brand-new DBs.
MIGRATIONS is the ordered list of steps that bring an existing DB up to it.
Uses raw sqlite3 connections, never get_db().
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, NamedTuple, Sequence

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_SCHEMA_PATH = _DATA_DIR / "schema.sql"
_BASELINE_PATH = _DATA_DIR / "migrations" / "v1_baseline.sql"

_FORBIDDEN_PREFIXES = (
    "BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE", "VACUUM", "PRAGMA FOREIGN_KEYS",
)


class SchemaError(Exception):
    """Base for upgrade failures; the CLI and serve() catch this."""


class SchemaTooNewError(SchemaError):
    def __init__(self, found: int, latest: int):
        self.found = found
        self.latest = latest
        super().__init__(
            f".drift/design.db is schema v{found}, newer than this drift supports "
            f"(v{latest}). Update drift; nothing was changed."
        )


class MigrationError(SchemaError):
    def __init__(self, version: int, name: str, old_version: int, backup: Path, cause: object):
        self.version = version
        self.name = name
        self.old_version = old_version
        self.backup = backup
        super().__init__(
            f"schema upgrade failed at step v{version} '{name}': {cause}. "
            f"design.db is unchanged at v{old_version}; backup at {backup}."
        )


class StepConn:
    """The only surface a step gets: execute(). No script, commit or transaction control."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def execute(self, sql: str, params: Sequence | Mapping = ()) -> sqlite3.Cursor:
        head = sql.strip().upper()
        assert not head.startswith(_FORBIDDEN_PREFIXES), f"step may not run: {sql.strip()[:40]!r}"
        return self._conn.execute(sql, params)


@dataclass(frozen=True)
class Step:
    version: int  # version the DB has after this step
    name: str
    apply: Callable[[StepConn], None]


class UpgradeResult(NamedTuple):
    old_version: int
    new_version: int
    backup: Path


def split_statements(sql: str) -> list[str]:
    """Split a SQL script into complete statements; trailing comments are dropped."""
    out: list[str] = []
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf)
            buf = ""
    rest = "\n".join(
        ln for ln in buf.splitlines() if ln.strip() and not ln.strip().startswith("--")
    )
    if rest:
        raise ValueError("incomplete SQL statement at end of script")
    return out


def _v1_baseline(conn: StepConn) -> None:
    for stmt in split_statements(_BASELINE_PATH.read_text(encoding="utf-8")):
        conn.execute(stmt)


# Same text as the tail of schema.sql (a test compares fresh and upgraded DBs).
_BOARD_POSITIONS_SQL = """
-- ---------------------------------------------------------------------------
-- Board positions (g-016): where a variant frame sits on its entity's board.
-- Keyed (entity_type, variant_id); rows go away with their variant (triggers).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS board_positions (
    entity_type TEXT    NOT NULL CHECK (entity_type IN ('screen', 'component')),
    variant_id  INTEGER NOT NULL CHECK (variant_id > 0),
    x           REAL    NOT NULL CHECK (x BETWEEN -1e9 AND 1e9),
    y           REAL    NOT NULL CHECK (y BETWEEN -1e9 AND 1e9),
    PRIMARY KEY (entity_type, variant_id)
) WITHOUT ROWID;

CREATE TRIGGER IF NOT EXISTS board_positions_screen_variant_delete
AFTER DELETE ON screen_variants
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'screen' AND variant_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS board_positions_component_variant_delete
AFTER DELETE ON component_variants
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'component' AND variant_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS board_positions_screen_variant_move
AFTER UPDATE OF screen_id ON screen_variants
WHEN NEW.screen_id IS NOT OLD.screen_id
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'screen' AND variant_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS board_positions_component_variant_move
AFTER UPDATE OF component_id ON component_variants
WHEN NEW.component_id IS NOT OLD.component_id
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'component' AND variant_id = OLD.id;
END;
"""


def _v2_board_positions(conn: StepConn) -> None:
    for stmt in split_statements(_BOARD_POSITIONS_SQL):
        conn.execute(stmt)


# Same text as the matching blocks of schema.sql (a test compares fresh and upgraded DBs).
_VARIANTS_SQL = """
CREATE TABLE IF NOT EXISTS variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id      INTEGER REFERENCES screens(id) ON DELETE CASCADE,
    component_id   INTEGER REFERENCES components(id) ON DELETE CASCADE,
    flow_id        INTEGER REFERENCES flows(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now')),
    CHECK ((screen_id IS NOT NULL) + (component_id IS NOT NULL) + (flow_id IS NOT NULL) = 1)
);
CREATE INDEX IF NOT EXISTS idx_variants_screen ON variants(screen_id);
CREATE INDEX IF NOT EXISTS idx_variants_component ON variants(component_id);
CREATE INDEX IF NOT EXISTS idx_variants_flow ON variants(flow_id);
"""

_BOARD_POSITIONS_V3_SQL = """
-- ---------------------------------------------------------------------------
-- Board positions (g-016): where a variant frame sits on its entity's board.
-- Keyed by variant id; a row goes with its variant (FK) or when it moves parent (trigger).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS board_positions (
    variant_id INTEGER PRIMARY KEY REFERENCES variants(id) ON DELETE CASCADE,
    x          REAL    NOT NULL CHECK (x BETWEEN -1e9 AND 1e9),
    y          REAL    NOT NULL CHECK (y BETWEEN -1e9 AND 1e9)
) WITHOUT ROWID;

CREATE TRIGGER IF NOT EXISTS board_positions_variant_move
AFTER UPDATE OF screen_id, component_id, flow_id ON variants
WHEN NEW.screen_id IS NOT OLD.screen_id OR NEW.component_id IS NOT OLD.component_id OR NEW.flow_id IS NOT OLD.flow_id
BEGIN
    DELETE FROM board_positions WHERE variant_id = OLD.id;
END;
"""

_COMPONENT_USAGE_SQL = """
-- component_usage: manual links (origin='manual', file NULL) and
-- scanner-derived links (origin='scanned', file/variant_id set) coexist.
-- A surrogate key lets both kinds of row exist for the same pair.
CREATE TABLE IF NOT EXISTS component_usage (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    screen_id    INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    origin       TEXT NOT NULL DEFAULT 'manual' CHECK(origin IN ('manual','scanned')),
    variant_id   INTEGER REFERENCES variants(id) ON DELETE SET NULL,
    file         TEXT,
    UNIQUE(component_id, screen_id, origin, file)
);
"""

_DELTAS_SQL = """
CREATE TABLE IF NOT EXISTS deltas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type  TEXT NOT NULL CHECK(entity_type IN ('screen','component','flow')),
    entity_id    INTEGER NOT NULL,
    variant_id   INTEGER REFERENCES variants(id) ON DELETE SET NULL,
    type         TEXT NOT NULL,
    target       TEXT,
    from_val     TEXT,
    to_val       TEXT,
    reason       TEXT,
    outcome_type TEXT CHECK(outcome_type IS NULL OR outcome_type IN ('accepted','rejected','revised')),
    created_at   TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_deltas_entity ON deltas(entity_type, entity_id);
"""

_OLD_VARIANT_TABLES = (("screen", "screen_variants", "screen_id"),
                       ("component", "component_variants", "component_id"),
                       ("flow", "flow_variants", "flow_id"))
_COPY_COLUMNS = ("file", "label", "ui_description", "screenshot", "notes", "rationale", "flag", "flag_reason", "created_at")


def _seq(conn: StepConn, table: str) -> int:
    row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
    return row[0] if row else 0


def _set_seq(conn: StepConn, table: str, seq: int) -> None:
    if seq == 0:
        return
    if conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (seq, table)).rowcount == 0:
        conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq))


def _rebuild(conn: StepConn, table: str, create_sql: str, old_index: str | None, map_row: Callable[[tuple], tuple]) -> None:
    """Rebuild `table` under its final name with a variant_id FK; map_row rewrites each old row."""
    seq = _seq(conn, table)
    aside = f"_{table}_v2"
    conn.execute(f"ALTER TABLE {table} RENAME TO {aside}")
    if old_index:
        conn.execute(f"DROP INDEX {old_index}")
    for stmt in split_statements(create_sql):
        conn.execute(stmt)
    rows = conn.execute(f"SELECT * FROM {aside}").fetchall()
    marks = ", ".join("?" * len(rows[0])) if rows else ""
    for row in rows:
        conn.execute(f"INSERT INTO {table} VALUES ({marks})", map_row(tuple(row)))
    conn.execute(f"DROP TABLE {aside}")
    _set_seq(conn, table, seq)


def _v3_one_variants_table(conn: StepConn) -> None:
    floor = 0
    old: list[tuple] = []
    for kind, table, fk in _OLD_VARIANT_TABLES:
        floor = max(floor, _seq(conn, table), conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0])
        cols = ", ".join(_COPY_COLUMNS)
        for r in conn.execute(f"SELECT id, {fk}, {cols} FROM {table}").fetchall():
            old.append((kind, *r))
    rank = {kind: i for i, (kind, _, _) in enumerate(_OLD_VARIANT_TABLES)}
    old.sort(key=lambda r: (r[-1] or "", rank[r[0]], r[1]))  # created_at is the last column
    for stmt in split_statements(_VARIANTS_SQL):
        conn.execute(stmt)
    fk_column = {kind: fk for kind, _, fk in _OLD_VARIANT_TABLES}
    idmap: dict[tuple[str, int], int] = {}
    parents: dict[int, int] = {}
    cols = ", ".join(_COPY_COLUMNS)
    for i, (kind, old_id, parent, *rest) in enumerate(old, start=1):
        new_id = floor + i
        idmap[(kind, old_id)] = new_id
        if kind == "screen":
            parents[old_id] = parent
        conn.execute(
            f"INSERT INTO variants (id, {fk_column[kind]}, {cols}) VALUES (?, ?{', ?' * len(_COPY_COLUMNS)})",
            (new_id, parent, *rest),
        )
    _set_seq(conn, "variants", floor + len(old))

    positions = conn.execute("SELECT entity_type, variant_id, x, y FROM board_positions").fetchall()
    conn.execute("DROP TABLE screen_variants")
    conn.execute("DROP TABLE component_variants")
    conn.execute("DROP TABLE flow_variants")
    conn.execute("DROP TABLE board_positions")
    for stmt in split_statements(_BOARD_POSITIONS_V3_SQL):
        conn.execute(stmt)
    for kind, old_id, x, y in positions:
        if (kind, old_id) in idmap:
            conn.execute("INSERT INTO board_positions (variant_id, x, y) VALUES (?, ?, ?)", (idmap[(kind, old_id)], x, y))

    # deltas columns: id, entity_type, entity_id, variant_id, ...
    def map_delta(row: tuple) -> tuple:
        return (*row[:3], idmap.get((row[1], row[3])), *row[4:])

    # component_usage columns: id, component_id, screen_id, origin, variant_id, file
    def map_usage(row: tuple) -> tuple:
        new = idmap.get(("screen", row[4]))
        if new is not None and parents.get(row[4]) != row[2]:
            new = None
        return (*row[:4], new, *row[5:])

    _rebuild(conn, "deltas", _DELTAS_SQL, "idx_deltas_entity", map_delta)
    _rebuild(conn, "component_usage", _COMPONENT_USAGE_SQL, None, map_usage)


# Same text as the matching blocks of schema.sql (a test compares fresh and upgraded DBs).
_SCREEN_TYPES_SQL = """
CREATE TABLE IF NOT EXISTS screen_types (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE CHECK (length(name) BETWEEN 1 AND 40 AND name GLOB '[a-z0-9]*' AND name NOT GLOB '*[^a-z0-9-]*'),
    width      INTEGER NOT NULL CHECK (width BETWEEN 1 AND 10000),
    height     INTEGER NOT NULL CHECK (height BETWEEN 1 AND 10000),
    created_at TEXT DEFAULT (datetime('now'))
);
INSERT INTO screen_types (name, width, height) VALUES ('desktop', 1280, 800);
"""

_VARIANTS_V4_SQL = """
CREATE TABLE IF NOT EXISTS variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id      INTEGER REFERENCES screens(id) ON DELETE CASCADE,
    component_id   INTEGER REFERENCES components(id) ON DELETE CASCADE,
    flow_id        INTEGER REFERENCES flows(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now')),
    screen_type_id INTEGER REFERENCES screen_types(id) ON DELETE RESTRICT,
    CHECK ((screen_id IS NOT NULL) + (component_id IS NOT NULL) + (flow_id IS NOT NULL) = 1),
    CHECK ((screen_type_id IS NULL) = (screen_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_variants_screen ON variants(screen_id);
CREATE INDEX IF NOT EXISTS idx_variants_component ON variants(component_id);
CREATE INDEX IF NOT EXISTS idx_variants_flow ON variants(flow_id);
CREATE INDEX IF NOT EXISTS idx_variants_screen_type ON variants(screen_type_id);
"""

_VARIANT_MOVE_TRIGGER_SQL = """
CREATE TRIGGER IF NOT EXISTS board_positions_variant_move
AFTER UPDATE OF screen_id, component_id, flow_id ON variants
WHEN NEW.screen_id IS NOT OLD.screen_id OR NEW.component_id IS NOT OLD.component_id OR NEW.flow_id IS NOT OLD.flow_id
BEGIN
    DELETE FROM board_positions WHERE variant_id = OLD.id;
END;
"""

_V4_COPY_COLUMNS = ("id", "screen_id", "component_id", "flow_id", *_COPY_COLUMNS)


def _v4_screen_types(conn: StepConn) -> None:
    for stmt in split_statements(_SCREEN_TYPES_SQL):
        conn.execute(stmt)
    desktop_id = conn.execute("SELECT id FROM screen_types WHERE name = 'desktop'").fetchone()[0]
    seq = _seq(conn, "variants")
    # legacy rename: the FKs in board_positions, deltas and component_usage keep naming "variants"
    conn.execute("PRAGMA legacy_alter_table = ON")
    conn.execute("ALTER TABLE variants RENAME TO _variants_v3")
    conn.execute("DROP TRIGGER board_positions_variant_move")
    for index in ("idx_variants_screen", "idx_variants_component", "idx_variants_flow"):
        conn.execute(f"DROP INDEX {index}")
    for stmt in split_statements(_VARIANTS_V4_SQL) + split_statements(_VARIANT_MOVE_TRIGGER_SQL):
        conn.execute(stmt)
    cols = ", ".join(_V4_COPY_COLUMNS)
    conn.execute(
        f"INSERT INTO variants ({cols}, screen_type_id) "
        f"SELECT {cols}, CASE WHEN screen_id IS NOT NULL THEN ? END FROM _variants_v3",
        (desktop_id,),
    )
    conn.execute("DROP TABLE _variants_v3")
    _set_seq(conn, "variants", seq)
    conn.execute("PRAGMA legacy_alter_table = OFF")


_DEAD_TABLES = (
    "color_combo_members", "color_combos", "color_refs", "settings",
    "impl_links", "checklist_items", "rules", "suggestions",
)


def _v5_drop_dead_tables(conn: StepConn) -> None:
    """Features cut earlier (suggestions, rules, checklist, impl links, settings, color refs)."""
    for table in _DEAD_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")


_SCREEN_TYPE_NA_SQL = """
CREATE TABLE IF NOT EXISTS screen_type_na (
    screen_id      INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    screen_type_id INTEGER NOT NULL REFERENCES screen_types(id) ON DELETE CASCADE,
    PRIMARY KEY (screen_id, screen_type_id)
) WITHOUT ROWID;
"""


def _v6_screen_type_na(conn: StepConn) -> None:
    """Per-screen N/A marks: a screen that needs no variant of a screen type."""
    for stmt in split_statements(_SCREEN_TYPE_NA_SQL):
        conn.execute(stmt)


_LIST_ORDER_TABLES = ("screens", "components", "flows")


def _v7_list_order(conn: StepConn) -> None:
    """Manual list-board order: NULL sort_order means "not placed yet" and sorts last."""
    for table in _LIST_ORDER_TABLES:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN sort_order INTEGER")


# Same text as the matching blocks of schema.sql.
_FLOW_GRAPH_SQL = """
CREATE TABLE IF NOT EXISTS flow_steps (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_id    INTEGER NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    screen_id  INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_flow_steps_flow ON flow_steps(flow_id);

CREATE TABLE IF NOT EXISTS flow_edges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_id    INTEGER NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    from_step  INTEGER NOT NULL REFERENCES flow_steps(id) ON DELETE CASCADE,
    to_step    INTEGER NOT NULL REFERENCES flow_steps(id) ON DELETE CASCADE,
    label      TEXT,
    UNIQUE (from_step, to_step),
    CHECK (from_step <> to_step)
);
CREATE INDEX IF NOT EXISTS idx_flow_edges_flow ON flow_edges(flow_id);
"""

_VARIANTS_V8_SQL = """
CREATE TABLE IF NOT EXISTS variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id      INTEGER REFERENCES screens(id) ON DELETE CASCADE,
    component_id   INTEGER REFERENCES components(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now')),
    screen_type_id INTEGER REFERENCES screen_types(id) ON DELETE RESTRICT,
    CHECK ((screen_id IS NOT NULL) + (component_id IS NOT NULL) = 1),
    CHECK ((screen_type_id IS NULL) = (screen_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_variants_screen ON variants(screen_id);
CREATE INDEX IF NOT EXISTS idx_variants_component ON variants(component_id);
CREATE INDEX IF NOT EXISTS idx_variants_screen_type ON variants(screen_type_id);

CREATE TRIGGER IF NOT EXISTS board_positions_variant_move
AFTER UPDATE OF screen_id, component_id ON variants
WHEN NEW.screen_id IS NOT OLD.screen_id OR NEW.component_id IS NOT OLD.component_id
BEGIN
    DELETE FROM board_positions WHERE variant_id = OLD.id;
END;
"""

_V8_COPY_COLUMNS = ("id", "screen_id", "component_id", *_COPY_COLUMNS, "screen_type_id")


def _v8_flow_graph(conn: StepConn) -> None:
    """Flows become graphs (steps + arrows); flows lose their own variants and selected file.

    Old links become steps in link order, joined in a line. Foreign keys are off during
    upgrades, so the rows that pointed at flow variants are cleared by hand.
    """
    for stmt in split_statements(_FLOW_GRAPH_SQL):
        conn.execute(stmt)
    for (flow_id,) in conn.execute("SELECT DISTINCT flow_id FROM flow_screens").fetchall():
        prev = None
        rows = conn.execute("SELECT screen_id FROM flow_screens WHERE flow_id = ? ORDER BY rowid", (flow_id,)).fetchall()
        for pos, (screen_id,) in enumerate(rows):
            step = conn.execute("INSERT INTO flow_steps (flow_id, screen_id, position) VALUES (?, ?, ?)",
                                (flow_id, screen_id, pos)).lastrowid
            if prev is not None:
                conn.execute("INSERT INTO flow_edges (flow_id, from_step, to_step) VALUES (?, ?, ?)", (flow_id, prev, step))
            prev = step
    conn.execute("DROP TABLE flow_screens")

    flow_variants = "SELECT id FROM variants WHERE flow_id IS NOT NULL"
    conn.execute(f"DELETE FROM board_positions WHERE variant_id IN ({flow_variants})")
    conn.execute(f"UPDATE deltas SET variant_id = NULL WHERE variant_id IN ({flow_variants})")
    conn.execute(f"UPDATE component_usage SET variant_id = NULL WHERE variant_id IN ({flow_variants})")
    conn.execute("DELETE FROM element_usage WHERE host_type = 'flow'")
    seq = _seq(conn, "variants")
    conn.execute("PRAGMA legacy_alter_table = ON")
    conn.execute("ALTER TABLE variants RENAME TO _variants_v7")
    conn.execute("DROP TRIGGER board_positions_variant_move")
    for index in ("idx_variants_screen", "idx_variants_component", "idx_variants_flow", "idx_variants_screen_type"):
        conn.execute(f"DROP INDEX {index}")
    for stmt in split_statements(_VARIANTS_V8_SQL):
        conn.execute(stmt)
    cols = ", ".join(_V8_COPY_COLUMNS)
    conn.execute(f"INSERT INTO variants ({cols}) SELECT {cols} FROM _variants_v7 WHERE flow_id IS NULL")
    conn.execute("DROP TABLE _variants_v7")
    _set_seq(conn, "variants", seq)
    conn.execute("PRAGMA legacy_alter_table = OFF")
    conn.execute("ALTER TABLE flows DROP COLUMN selected_file")


_DEAD_COLUMNS = (
    ("variants", "screenshot"), ("elements", "status"),
    ("file_signatures", "structural_sig"), ("file_signatures", "shingles"),
)


def _v9_drop_dead_columns(conn: StepConn) -> None:
    """Columns written but never read: variant screenshot path, element status, scan fingerprints.

    Also rewrites ISO stamps ("2026-01-02T03:04:05+00:00", from the old clock.now()) as
    datetime('now') text ("2026-01-02 03:04:05"), so every *_at column sorts in one format.
    """
    for table, column in _DEAD_COLUMNS:
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        for column in [r[1] for r in conn.execute(f"PRAGMA table_info({table})") if r[1].endswith("_at")]:
            conn.execute(f"UPDATE {table} SET {column} = replace(substr({column}, 1, 19), 'T', ' ') "
                         f"WHERE {column} LIKE '____-__-__T%'")


_V10_DEAD_COLUMNS = (
    ("screens", "usage"), ("components", "usage"), ("flows", "usage"),
    ("flows", "hypothesis"), ("flows", "focus"),
    ("variants", "ui_description"), ("variants", "notes"), ("variants", "flag"), ("variants", "flag_reason"),
)


def _v10_trim_cli_fields(conn: StepConn) -> None:
    """Fields no command writes any more (usage, flow hypothesis/focus, variant description/notes/flag)
    and hand-made component links (usage now comes from scans only)."""
    for table, column in _V10_DEAD_COLUMNS:
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.execute("DELETE FROM component_usage WHERE origin = 'manual'")


def _v11_component_usage_without_origin(conn: StepConn) -> None:
    """component_usage rows all come from scans now: rebuild without `origin` (and its 'manual' CHECK)."""
    seq = _seq(conn, "component_usage")
    conn.execute("ALTER TABLE component_usage RENAME TO _component_usage_v10")
    conn.execute("""
        CREATE TABLE component_usage (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
            screen_id    INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
            variant_id   INTEGER REFERENCES variants(id) ON DELETE SET NULL,
            file         TEXT NOT NULL,
            UNIQUE(component_id, screen_id, file)
        )
    """)
    conn.execute("INSERT OR IGNORE INTO component_usage (id, component_id, screen_id, variant_id, file) "
                 "SELECT id, component_id, screen_id, variant_id, file FROM _component_usage_v10 "
                 "WHERE origin = 'scanned' AND file IS NOT NULL")
    conn.execute("DROP TABLE _component_usage_v10")
    _set_seq(conn, "component_usage", seq)


def _v12_drop_nesting_and_usage_variant(conn: StepConn) -> None:
    """Screens no longer nest (drop screens.parent_id) and component_usage loses variant_id (always NULL).

    Both columns carry a foreign key, which DROP COLUMN refuses, so each table is rebuilt: new table,
    copy, drop old, rename. Legacy alter mode keeps the other tables' references pointing at the name.
    """
    conn.execute("PRAGMA legacy_alter_table = ON")
    usage_seq = _seq(conn, "component_usage")
    conn.execute("""
        CREATE TABLE component_usage_new (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
            screen_id    INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
            file         TEXT NOT NULL,
            UNIQUE(component_id, screen_id, file)
        )
    """)
    conn.execute("INSERT OR IGNORE INTO component_usage_new (id, component_id, screen_id, file) "
                 "SELECT id, component_id, screen_id, file FROM component_usage")
    conn.execute("DROP TABLE component_usage")
    conn.execute("ALTER TABLE component_usage_new RENAME TO component_usage")
    _set_seq(conn, "component_usage", usage_seq)

    screens_seq = _seq(conn, "screens")
    columns = ("id, name, description, selected_file, rationale, hypothesis, focus, needs_review, "
               "status, created_at, updated_at, sort_order")
    conn.execute("""
        CREATE TABLE screens_new (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            description   TEXT,
            selected_file TEXT,
            rationale     TEXT,
            hypothesis    TEXT,
            focus         TEXT,
            needs_review  INTEGER NOT NULL DEFAULT 0,
            status        TEXT NOT NULL DEFAULT 'exploring'
                          CHECK(status IN ('exploring','approved','finalised')),
            created_at    TEXT DEFAULT (datetime('now')),
            updated_at    TEXT DEFAULT (datetime('now')),
            sort_order    INTEGER
        )
    """)
    conn.execute(f"INSERT INTO screens_new ({columns}) SELECT {columns} FROM screens")
    conn.execute("DROP TABLE screens")
    conn.execute("ALTER TABLE screens_new RENAME TO screens")
    _set_seq(conn, "screens", screens_seq)
    conn.execute("PRAGMA legacy_alter_table = OFF")


def _v13_drop_flow_edges(conn: StepConn) -> None:
    """Flow arrows are no longer stored: they are the /screen/<id> links in the design files."""
    conn.execute("DROP TABLE flow_edges")


def _v14_context_reads(conn: StepConn) -> None:
    """Remember when `drift context` last ran per entity, for its "since last context" block."""
    conn.execute("""
        CREATE TABLE context_reads (
            entity_type TEXT NOT NULL CHECK(entity_type IN ('screen','component','flow','project')),
            entity_id   INTEGER NOT NULL,
                    read_at     TEXT NOT NULL,
            last_delta_id                INTEGER NOT NULL DEFAULT 0,
            last_variant_id              INTEGER NOT NULL DEFAULT 0,
            last_element_history_id      INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (entity_type, entity_id)
        ) WITHOUT ROWID
    """)


# Same text as the approval_conditions block of schema.sql.
_APPROVAL_CONDITIONS_SQL = """
CREATE TABLE IF NOT EXISTS approval_conditions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT    NOT NULL CHECK(entity_type IN ('screen','component','flow')),
    entity_id   INTEGER NOT NULL CHECK(entity_id > 0),
    text        TEXT    NOT NULL CHECK(length(trim(text)) > 0),
    status      TEXT    NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','waived')),
    note        TEXT,
    created_at  TEXT    NOT NULL,
    closed_at   TEXT,
    CHECK ((status = 'open') = (closed_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_approval_conditions_entity ON approval_conditions(entity_type, entity_id);
"""


def _v15_screen_context_conditions(conn: StepConn) -> None:
    """A screen's usage context (free text) and conditions attached to an approval."""
    conn.execute("ALTER TABLE screens ADD COLUMN context TEXT")
    for stmt in split_statements(_APPROVAL_CONDITIONS_SQL):
        conn.execute(stmt)


def _v16_notes(conn: StepConn) -> None:
    """Design notes (review and handoff), and a note watermark for the "since last context" block."""
    conn.execute("""
        CREATE TABLE notes (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL CHECK(entity_type IN ('screen','component','flow')),
            entity_id   INTEGER NOT NULL,
            variant_id  INTEGER REFERENCES variants(id) ON DELETE SET NULL,
            kind        TEXT NOT NULL CHECK(kind IN ('review','handoff')),
            author      TEXT NOT NULL CHECK(author IN ('user','claude')),
            body        TEXT NOT NULL,
            resolved_at TEXT,
            resolved_by TEXT CHECK(resolved_by IS NULL OR resolved_by IN ('user','claude')),
            created_at  TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX idx_notes_entity ON notes(entity_type, entity_id)")
    conn.execute("ALTER TABLE context_reads ADD COLUMN last_note_id INTEGER NOT NULL DEFAULT 0")


MIGRATIONS: tuple[Step, ...] = (
    Step(1, "baseline", _v1_baseline),
    Step(2, "board_positions", _v2_board_positions),
    Step(3, "one_variants_table", _v3_one_variants_table),
    Step(4, "screen_types", _v4_screen_types),
    Step(5, "drop_dead_tables", _v5_drop_dead_tables),
    Step(6, "screen_type_na", _v6_screen_type_na),
    Step(7, "list_order", _v7_list_order),
    Step(8, "flow_graph", _v8_flow_graph),
    Step(9, "drop_dead_columns", _v9_drop_dead_columns),
    Step(10, "trim_cli_fields", _v10_trim_cli_fields),
    Step(11, "component_usage_without_origin", _v11_component_usage_without_origin),
    Step(12, "drop_nesting_and_usage_variant", _v12_drop_nesting_and_usage_variant),
    Step(13, "drop_flow_edges", _v13_drop_flow_edges),
    Step(14, "context_reads", _v14_context_reads),
    Step(15, "screen_context_conditions", _v15_screen_context_conditions),
    Step(16, "notes", _v16_notes),
)


def _check_steps(steps: Sequence[Step]) -> None:
    assert steps, "steps must not be empty"
    assert [s.version for s in steps] == list(range(1, len(steps) + 1)), "step versions must be 1..N in order"
    names = [s.name for s in steps]
    assert all(names) and len(set(names)) == len(names), "step names must be unique and non-empty"


_check_steps(MIGRATIONS)
LATEST: int = MIGRATIONS[-1].version


def read_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def backup_path(db_path: Path, old_version: int) -> Path:
    first = db_path.with_name(f"{db_path.name}.bak-v{old_version}")
    if not first.exists():
        return first
    for n in range(1, 1000):
        cand = db_path.with_name(f"{db_path.name}.bak-v{old_version}.{n}")
        if not cand.exists():
            return cand
    raise AssertionError("too many backups for this version")


def _backup(db_path: Path, bak: Path) -> None:
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(bak)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def upgrade(db_path: Path, steps: Sequence[Step] = MIGRATIONS) -> UpgradeResult | None:
    """Bring db_path to the latest schema version. None when already current."""
    _check_steps(steps)
    db_path = Path(db_path)
    assert db_path.exists(), f"no DB at {db_path}"

    latest = steps[-1].version
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        v = read_version(conn)
        if v == latest:
            return None
        if v > latest:
            raise SchemaTooNewError(v, latest)

        conn.execute("BEGIN IMMEDIATE")
        v = read_version(conn)
        if v == latest:
            conn.execute("ROLLBACK")
            return None
        if v > latest:
            conn.execute("ROLLBACK")
            raise SchemaTooNewError(v, latest)

        bak = backup_path(db_path, v)
        try:
            _backup(db_path, bak)
        except BaseException:
            conn.execute("ROLLBACK")
            raise

        step_conn = StepConn(conn)
        for step in steps:
            if step.version <= v:
                continue
            try:
                step.apply(step_conn)
            except Exception as exc:
                conn.execute("ROLLBACK")
                raise MigrationError(step.version, step.name, v, bak, exc) from exc

        bad = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            conn.execute("ROLLBACK")
            raise MigrationError(
                latest, "foreign_key_check", v, bak, f"foreign key violation in table '{bad[0][0]}'"
            )

        assert isinstance(latest, int)
        conn.execute(f"PRAGMA user_version = {latest}")
        conn.execute("COMMIT")
        return UpgradeResult(v, latest, bak)
    finally:
        conn.close()


def create_fresh(conn: sqlite3.Connection, latest: int = LATEST) -> None:
    """Build the latest schema on a DB with no user tables. conn has isolation_level=None."""
    assert isinstance(latest, int)
    conn.execute("BEGIN IMMEDIATE")
    try:
        for stmt in split_statements(_SCHEMA_PATH.read_text(encoding="utf-8")):
            conn.execute(stmt)
        conn.execute(f"PRAGMA user_version = {latest}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

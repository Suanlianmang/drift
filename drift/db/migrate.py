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


MIGRATIONS: tuple[Step, ...] = (
    Step(1, "baseline", _v1_baseline),
    Step(2, "board_positions", _v2_board_positions),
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
    assert str(db_path) != ":memory:", "cannot upgrade an in-memory DB"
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

"""
db/elements.py — element identity CRUD: elements, element_params,
element_param_history, element_usage.

An element identity is declared via `data-drift="role/variant"` in markup.
`key` is always `"{role}/{variant}"`.
"""

import re
import sqlite3

from drift import clock
from drift.db import get_db, row_to_dict

VALID_ORIGINS = {"scanned", "manual"}
VALID_PARAM_SOURCES = {"set", "scan", "fork"}
VALID_STATUSES = {"exploring", "approved", "finalised"}

# role/variant become a CSS attribute-selector value (server/api.py's
# generate_elements_css emits [data-drift="role/variant"]); the scanner
# auto-creates identities from any data-drift="..." attribute found in
# design markup, so this charset is the actual boundary against a crafted
# attribute value injecting CSS into the stylesheet served to every page.
_RE_KEY_PART = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

# A param becomes `--name: value;` inside its element's block in elements.css,
# so the name must be a plain custom-property name and the value must not be
# able to end the declaration or the block.
_RE_PARAM_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
_PARAM_VALUE_BANNED = set("{};\n\r")


def param_problem(name: str, value: str) -> str | None:
    """Why this param cannot go into elements.css, or None when it can."""
    if not _RE_PARAM_NAME.match(name):
        return f"param name {name!r} may only use letters, digits, '-' and '_' (no leading '--')."
    if _PARAM_VALUE_BANNED & set(value):
        return f"param value for {name!r} may not contain {{, }}, ; or a line break."
    return None

# DELETE ... RETURNING needs SQLite >= 3.35 (Python's bundled sqlite3 varies
# by platform/build) — unset_param uses it to make its read-then-remove one
# atomic statement instead of a SELECT followed by a separate DELETE, which
# would otherwise leave a window where another connection could delete the
# same row in between, after which the (now stale) SELECT result would be
# reported as "removed" even though nothing was actually deleted.
_SQLITE_SUPPORTS_RETURNING = tuple(int(part) for part in sqlite3.sqlite_version.split(".")) >= (3, 35, 0)


def _make_key(role: str, variant: str) -> str:
    role, variant = role.strip(), variant.strip()
    if not _RE_KEY_PART.match(role):
        raise ValueError(f"role must match {_RE_KEY_PART.pattern!r}: {role!r}")
    if not _RE_KEY_PART.match(variant):
        raise ValueError(f"variant must match {_RE_KEY_PART.pattern!r}: {variant!r}")
    return f"{role}/{variant}"


def _attach_params(conn: sqlite3.Connection, element: dict) -> dict:
    rows = conn.execute(
        "SELECT name, value FROM element_params WHERE element_id = ? ORDER BY name", (element["id"],)
    ).fetchall()
    element["params"] = {r["name"]: r["value"] for r in rows}
    return element


def list_elements(db_path=None) -> list[dict]:
    """Return every element identity with its current params."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT * FROM elements ORDER BY role, variant").fetchall()
    result = [_attach_params(conn, row_to_dict(r)) for r in rows]
    conn.close()
    return result


def get_element_by_id(element_id: int, db_path=None) -> dict | None:
    """Return one element identity by row id, with current params."""
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM elements WHERE id = ?", (element_id,)).fetchone()
    if row is None:
        conn.close()
        return None
    element = _attach_params(conn, row_to_dict(row))
    conn.close()
    return element


def get_element_by_key(key: str, db_path=None) -> dict | None:
    """Return one element identity by its "role/variant" key, with current params."""
    assert key and key.strip(), "key must not be empty"
    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM elements WHERE key = ?", (key,)).fetchone()
    if row is None:
        conn.close()
        return None
    element = _attach_params(conn, row_to_dict(row))
    conn.close()
    return element


def get_or_create_element(role: str, variant: str, origin: str = "scanned", db_path=None) -> dict:
    """Return the element for (role, variant), creating it if absent.

    Used by the scanner to auto-create unknown identities with
    origin='scanned', status='exploring', no params.
    """
    assert origin in VALID_ORIGINS, f"Invalid origin: {origin!r}"
    key = _make_key(role, variant)

    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM elements WHERE key = ?", (key,)).fetchone()
    if row is not None:
        element = _attach_params(conn, row_to_dict(row))
        conn.close()
        return element

    cursor = conn.execute(
        "INSERT INTO elements (key, role, variant, origin) VALUES (?, ?, ?, ?)",
        (key, role.strip(), variant.strip(), origin),
    )
    element_id = cursor.lastrowid
    assert element_id is not None, "INSERT into elements returned no rowid"
    conn.commit()
    conn.close()

    result = get_element_by_id(element_id, db_path)
    assert result is not None, f"Newly created element {element_id} not found"
    return result


def create_element(role: str, variant: str, db_path=None) -> dict:
    """Explicitly create a manual element identity (`drift elements add`)."""
    key = _make_key(role, variant)
    conn = get_db(db_path)
    exists = conn.execute("SELECT 1 FROM elements WHERE key = ?", (key,)).fetchone()
    if exists is not None:
        conn.close()
        raise ValueError(f"Element {key!r} already exists")
    conn.close()
    return get_or_create_element(role, variant, origin="manual", db_path=db_path)


def delete_element(element_id: int, db_path=None) -> bool:
    """Delete an element identity and its params/usage/history. Returns True if deleted."""
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    conn = get_db(db_path)
    cursor = conn.execute("DELETE FROM elements WHERE id = ?", (element_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def set_param(element_id: int, name: str, value: str, source: str = "set", db_path=None) -> dict:
    """Write the current value of a param and append to history.

    Does NOT touch param_prefs — approving is a separate, explicit step.
    """
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    assert name and name.strip(), "name must not be empty"
    assert value is not None and str(value).strip() != "", "value must not be empty"
    assert source in VALID_PARAM_SOURCES, f"Invalid source: {source!r}"
    name, value = name.strip(), str(value)
    problem = param_problem(name, value)
    if problem:
        raise ValueError(problem)

    conn = get_db(db_path)
    exists = conn.execute("SELECT 1 FROM elements WHERE id = ?", (element_id,)).fetchone()
    if exists is None:
        conn.close()
        raise ValueError(f"Element {element_id} not found")

    conn.execute(
        """
        INSERT INTO element_params (element_id, name, value, source, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(element_id, name) DO UPDATE SET value = excluded.value, source = excluded.source, updated_at = excluded.updated_at
        """,
        (element_id, name.strip(), str(value), source, clock.now()),
    )
    conn.execute(
        "INSERT INTO element_param_history (element_id, name, value, source) VALUES (?, ?, ?, ?)",
        (element_id, name.strip(), str(value), source),
    )
    conn.execute("UPDATE elements SET updated_at = ? WHERE id = ?", (clock.now(), element_id))
    conn.commit()
    conn.close()

    result = get_element_by_id(element_id, db_path)
    assert result is not None, f"Element {element_id} vanished after set_param"
    return result


def unset_param(element_id: int, name: str, db_path=None) -> dict | None:
    """Remove a param's current value from an element (undo of set_param).

    Returns the removed row {"name", "value", "source"}, or None if the
    element has no such param. Touches elements.updated_at, mirroring
    set_param's own bookkeeping.

    Does NOT write an element_param_history row: that table's
    CHECK(source IN ('set','scan','fork')) has no slot for an 'unset'
    event, and drift has no migration path to widen a CHECK constraint —
    the removal itself is visible from the param simply being gone from
    element_params.
    """
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    assert name and name.strip(), "name must not be empty"
    name = name.strip()

    conn = get_db(db_path)
    exists = conn.execute("SELECT 1 FROM elements WHERE id = ?", (element_id,)).fetchone()
    if exists is None:
        conn.close()
        raise ValueError(f"Element {element_id} not found")

    if _SQLITE_SUPPORTS_RETURNING:
        # One atomic statement: no window between reading the row and
        # removing it where a concurrent connection could delete it first.
        row = conn.execute(
            "DELETE FROM element_params WHERE element_id = ? AND name = ? "
            "RETURNING name, value, source",
            (element_id, name),
        ).fetchone()
        if row is None:
            conn.close()
            return None
        removed = row_to_dict(row)
    else:
        # RETURNING unsupported on this SQLite build — an explicit
        # transaction closes the same window: no other connection can see
        # (and delete) this row between the SELECT and the DELETE below.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT name, value, source FROM element_params WHERE element_id = ? AND name = ?",
            (element_id, name),
        ).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            conn.close()
            return None
        removed = row_to_dict(row)
        conn.execute("DELETE FROM element_params WHERE element_id = ? AND name = ?", (element_id, name))

    conn.execute("UPDATE elements SET updated_at = ? WHERE id = ?", (clock.now(), element_id))
    conn.commit()
    conn.close()
    return removed


def replace_scanned_params(element_id: int, params: dict[str, str], db_path=None) -> None:
    """Overwrite every source='scan' param for an element from a fresh scan pass.

    Manually 'set' params are left untouched — scanning never overwrites a
    deliberate override.
    """
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    assert isinstance(params, dict), f"params must be a dict: {params!r}"

    # One connection for the whole batch's reads, not one per param.
    conn = get_db(db_path)
    current_sources: dict[str, str | None] = {}
    for name in params:
        row = conn.execute(
            "SELECT source FROM element_params WHERE element_id = ? AND name = ?", (element_id, name)
        ).fetchone()
        current_sources[name] = row["source"] if row is not None else None
    conn.close()

    for name, value in params.items():
        if current_sources[name] is not None and current_sources[name] != "scan":
            continue
        if param_problem(name.strip(), str(value)):
            continue  # a value that would break elements.css stays in the file only
        set_param(element_id, name, value, source="scan", db_path=db_path)


def param_history(element_id: int, name: str | None = None, db_path=None) -> list[dict]:
    """Return the param write history for an element, newest first."""
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    conn = get_db(db_path)
    if name is not None:
        rows = conn.execute(
            "SELECT * FROM element_param_history WHERE element_id = ? AND name = ? ORDER BY created_at DESC",
            (element_id, name),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM element_param_history WHERE element_id = ? ORDER BY created_at DESC", (element_id,)
        ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def fork_element(from_key: str, variant: str, reason: str, resolved_prefs: dict[str, str], db_path=None) -> dict:
    """Create a new element identity forked from an existing one.

    Seeds params from the source element's current values, then overlays
    resolved_prefs (element -> role -> global) supplied by the caller
    (db/prefs.py owns resolution). Never overwrites the source's own params.
    """
    assert from_key and from_key.strip(), "from_key must not be empty"
    assert variant and variant.strip(), "variant must not be empty"
    assert reason and reason.strip(), "reason must not be empty (forks record why they diverged)"

    source = get_element_by_key(from_key, db_path)
    if source is None:
        raise ValueError(f"Source element {from_key!r} not found")

    new_key = _make_key(source["role"], variant)
    conn = get_db(db_path)
    exists = conn.execute("SELECT 1 FROM elements WHERE key = ?", (new_key,)).fetchone()
    if exists is not None:
        conn.close()
        raise ValueError(f"Element {new_key!r} already exists")

    cursor = conn.execute(
        "INSERT INTO elements (key, role, variant, parent_id, origin, fork_reason) VALUES (?, ?, ?, ?, 'manual', ?)",
        (new_key, source["role"], variant.strip(), source["id"], reason.strip()),
    )
    new_id = cursor.lastrowid
    assert new_id is not None, "INSERT into elements (fork) returned no rowid"
    conn.commit()
    conn.close()

    seeded = dict(resolved_prefs)
    seeded.update(source["params"])  # source's own explicit values win over resolved prefs
    for name, value in seeded.items():
        set_param(new_id, name, value, source="fork", db_path=db_path)

    result = get_element_by_id(new_id, db_path)
    assert result is not None, f"Forked element {new_id} not found"
    return result


def rebuild_usage(element_key_to_hosts: dict[str, list[tuple[str, int, str]]], db_path=None) -> None:
    """Replace element_usage wholesale from a scan pass.

    element_key_to_hosts: {element_key: [(host_type, host_id, file), ...]}
    Callers pass only the hosts derived from files actually rescanned; the
    scanner deletes stale rows for those files before calling this.
    """
    conn = get_db(db_path)
    for key, hosts in element_key_to_hosts.items():
        row = conn.execute("SELECT id FROM elements WHERE key = ?", (key,)).fetchone()
        if row is None:
            continue
        element_id = row["id"]
        for host_type, host_id, file in hosts:
            conn.execute(
                "INSERT OR IGNORE INTO element_usage (element_id, host_type, host_id, file) VALUES (?, ?, ?, ?)",
                (element_id, host_type, host_id, file),
            )
    conn.commit()
    conn.close()


def clear_usage_for_file(file: str, db_path=None) -> None:
    """Delete all element_usage rows recorded for a given file (scan prelude)."""
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    conn.execute("DELETE FROM element_usage WHERE file = ?", (file,))
    conn.commit()
    conn.close()


def usage_hosts_for_file(file: str, db_path=None) -> set[tuple[str, int]]:
    """The (host_type, host_id) pairs element_usage records for a file."""
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    rows = conn.execute("SELECT DISTINCT host_type, host_id FROM element_usage WHERE file = ?", (file,)).fetchall()
    conn.close()
    return {(r["host_type"], r["host_id"]) for r in rows}


def list_all_usage(db_path=None) -> list[dict]:
    """Every element_usage row, ordered by element, host type and host id."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT * FROM element_usage ORDER BY element_id, host_type, host_id").fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def list_usage(element_id: int, db_path=None) -> list[dict]:
    """Return every (host_type, host_id, file) referencing an element."""
    assert isinstance(element_id, int) and element_id > 0, f"element_id must be positive int: {element_id!r}"
    conn = get_db(db_path)
    rows = conn.execute(
        "SELECT * FROM element_usage WHERE element_id = ? ORDER BY host_type, host_id", (element_id,)
    ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]

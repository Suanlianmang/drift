"""
db/quality.py — suggestions, rules, checklist_items, impl_links, settings,
file_signatures. Supports P8 (audit/lint/rules) and P10 (checklist gate).
"""

import json

from drift import clock
from drift.db import get_db, row_to_dict

# ---------------------------------------------------------------------------
# file_signatures — incremental scan cache
# ---------------------------------------------------------------------------

def get_file_signature(file: str, db_path=None) -> dict | None:
    """Return the cached (mtime, size, signature, shingles) for a file, or None."""
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM file_signatures WHERE file = ?", (file,)).fetchone()
    conn.close()
    return row_to_dict(row) if row else None


def upsert_file_signature(file: str, mtime: float, size: int, structural_sig: str,
                           shingles: list[str], db_path=None) -> None:
    """Write or replace the scan cache row for a file."""
    assert file and file.strip(), "file must not be empty"
    assert isinstance(shingles, list), f"shingles must be a list: {shingles!r}"

    conn = get_db(db_path)
    conn.execute(
        """
        INSERT INTO file_signatures (file, mtime, size, structural_sig, shingles, scanned_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(file) DO UPDATE SET
            mtime = excluded.mtime, size = excluded.size, structural_sig = excluded.structural_sig,
            shingles = excluded.shingles, scanned_at = excluded.scanned_at
        """,
        (file, mtime, size, structural_sig, json.dumps(shingles), clock.now()),
    )
    conn.commit()
    conn.close()


def all_file_signatures(db_path=None) -> list[dict]:
    """Return every cached file signature (used by similarity/audit, P8)."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT * FROM file_signatures ORDER BY file").fetchall()
    conn.close()
    result = []
    for row in rows:
        d = row_to_dict(row)
        d["shingles"] = json.loads(d["shingles"])
        result.append(d)
    return result


# ---------------------------------------------------------------------------
# suggestions
# ---------------------------------------------------------------------------

def add_suggestion(kind: str, fingerprint: str, payload: dict, db_path=None) -> dict | None:
    """Insert a suggestion if its fingerprint is new. Returns None if it's a dupe."""
    assert kind and kind.strip(), "kind must not be empty"
    assert fingerprint and fingerprint.strip(), "fingerprint must not be empty"

    conn = get_db(db_path)
    existing = conn.execute("SELECT 1 FROM suggestions WHERE fingerprint = ?", (fingerprint,)).fetchone()
    if existing is not None:
        conn.close()
        return None

    cursor = conn.execute(
        "INSERT INTO suggestions (kind, fingerprint, payload) VALUES (?, ?, ?)",
        (kind, fingerprint, json.dumps(payload)),
    )
    suggestion_id = cursor.lastrowid
    assert suggestion_id is not None, "INSERT into suggestions returned no rowid"
    conn.commit()
    row = conn.execute("SELECT * FROM suggestions WHERE id = ?", (suggestion_id,)).fetchone()
    conn.close()
    result = row_to_dict(row)
    result["payload"] = json.loads(result["payload"])
    return result


def list_suggestions(status: str = "open", db_path=None) -> list[dict]:
    """Return suggestions filtered by status ('open' by default). Dismissed never resurfaces."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT * FROM suggestions WHERE status = ? ORDER BY created_at DESC", (status,)).fetchall()
    conn.close()
    result = []
    for row in rows:
        d = row_to_dict(row)
        d["payload"] = json.loads(d["payload"])
        result.append(d)
    return result


def dismiss_suggestion(suggestion_id: int, db_path=None) -> bool:
    """Mark a suggestion dismissed. Returns True if a row was updated."""
    assert isinstance(suggestion_id, int) and suggestion_id > 0, f"suggestion_id must be positive int: {suggestion_id!r}"
    conn = get_db(db_path)
    cursor = conn.execute(
        "UPDATE suggestions SET status = 'dismissed', dismissed_at = ? WHERE id = ? AND status = 'open'",
        (clock.now(), suggestion_id),
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------

def add_rule(target: str, to_val: str, description: str | None = None,
             source_suggestion_id: int | None = None, db_path=None) -> dict:
    """Insert a promoted rule."""
    assert target and target.strip(), "target must not be empty"
    assert to_val and to_val.strip(), "to_val must not be empty"

    conn = get_db(db_path)
    cursor = conn.execute(
        "INSERT INTO rules (target, to_val, description, source_suggestion_id) VALUES (?, ?, ?, ?)",
        (target, to_val, description, source_suggestion_id),
    )
    rule_id = cursor.lastrowid
    assert rule_id is not None, "INSERT into rules returned no rowid"
    conn.commit()
    row = conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
    conn.close()
    return row_to_dict(row)


def list_rules(db_path=None) -> list[dict]:
    """Return every promoted rule."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT * FROM rules ORDER BY created_at DESC").fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# checklist_items
# ---------------------------------------------------------------------------

DEFAULT_CHECKLIST_ITEMS = ("empty", "overflow", "error", "loading")


def ensure_checklist(entity_type: str, entity_id: int, db_path=None) -> list[dict]:
    """Lazily seed the default checklist items for an entity, then return them all."""
    assert isinstance(entity_id, int) and entity_id > 0, f"entity_id must be positive int: {entity_id!r}"

    conn = get_db(db_path)
    catalog_row = conn.execute("SELECT value FROM settings WHERE key = 'checklist_items'").fetchone()
    catalog = json.loads(catalog_row["value"]) if catalog_row else list(DEFAULT_CHECKLIST_ITEMS)

    for item in catalog:
        conn.execute(
            "INSERT OR IGNORE INTO checklist_items (entity_type, entity_id, item) VALUES (?, ?, ?)",
            (entity_type, entity_id, item),
        )
    conn.commit()

    rows = conn.execute(
        "SELECT * FROM checklist_items WHERE entity_type = ? AND entity_id = ? ORDER BY item",
        (entity_type, entity_id),
    ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def set_checklist_item(entity_type: str, entity_id: int, item: str, status: str, db_path=None) -> dict | None:
    """Set the status of one checklist item. Returns updated row or None if absent."""
    assert status in {"pending", "done", "na"}, f"Invalid checklist status: {status!r}"
    conn = get_db(db_path)
    cursor = conn.execute(
        "UPDATE checklist_items SET status = ?, updated_at = ? WHERE entity_type = ? AND entity_id = ? AND item = ?",
        (status, clock.now(), entity_type, entity_id, item),
    )
    if cursor.rowcount == 0:
        conn.close()
        return None
    conn.commit()
    row = conn.execute(
        "SELECT * FROM checklist_items WHERE entity_type = ? AND entity_id = ? AND item = ?",
        (entity_type, entity_id, item),
    ).fetchone()
    conn.close()
    return row_to_dict(row)


def checklist_complete(entity_type: str, entity_id: int, db_path=None) -> tuple[bool, list[str]]:
    """Return (all_done, pending_item_names) for the checklist gate."""
    items = ensure_checklist(entity_type, entity_id, db_path)
    pending = [i["item"] for i in items if i["status"] == "pending"]
    return (len(pending) == 0, pending)


# ---------------------------------------------------------------------------
# impl_links
# ---------------------------------------------------------------------------

def link_impl(screen_id: int, path: str, file_hash: str, db_path=None) -> dict:
    """Record (or refresh) a shipped-file link for a screen."""
    assert isinstance(screen_id, int) and screen_id > 0, f"screen_id must be positive int: {screen_id!r}"
    assert path and path.strip(), "path must not be empty"

    conn = get_db(db_path)
    existing = conn.execute(
        "SELECT id FROM impl_links WHERE screen_id = ? AND path = ?", (screen_id, path)
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE impl_links SET hash = ?, last_checked_at = ? WHERE id = ?",
            (file_hash, clock.now(), existing["id"]),
        )
        link_id = existing["id"]
    else:
        cursor = conn.execute(
            "INSERT INTO impl_links (screen_id, path, hash, last_checked_at) VALUES (?, ?, ?, ?)",
            (screen_id, path, file_hash, clock.now()),
        )
        link_id = cursor.lastrowid
        assert link_id is not None, "INSERT into impl_links returned no rowid"
    conn.commit()
    row = conn.execute("SELECT * FROM impl_links WHERE id = ?", (link_id,)).fetchone()
    conn.close()
    return row_to_dict(row)


def list_impl_links(screen_id: int | None = None, db_path=None) -> list[dict]:
    """Return impl_links, optionally filtered to one screen."""
    conn = get_db(db_path)
    if screen_id is not None:
        rows = conn.execute("SELECT * FROM impl_links WHERE screen_id = ?", (screen_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM impl_links").fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def get_setting(key: str, db_path=None) -> str | None:
    """Return a raw setting value, or None if unset."""
    conn = get_db(db_path)
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else None


def set_setting(key: str, value: str, db_path=None) -> None:
    """Write a setting value."""
    assert key and key.strip(), "key must not be empty"
    conn = get_db(db_path)
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
    conn.close()

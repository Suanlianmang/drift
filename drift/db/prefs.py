"""
db/prefs.py — param_prefs: approved defaults, resolved element -> role -> global.

Approving is the only way a value becomes a "preferred default". Setting a
param (db/elements.set_param) never touches this table.
"""

from drift import clock
from drift.db import get_db, row_to_dict
from drift.db.elements import get_element_by_id, get_element_by_key

VALID_SCOPES = ("element", "role", "global")
GLOBAL_SCOPE_KEY = "global"


def _assert_scope(scope: str) -> None:
    assert scope in VALID_SCOPES, f"Invalid scope: {scope!r}"


def upsert_pref(scope: str, scope_key: str, param: str, value: str, db_path=None) -> dict:
    """Write or bump one preferred value. Increments approve_count."""
    _assert_scope(scope)
    assert scope_key and scope_key.strip(), "scope_key must not be empty"
    assert param and param.strip(), "param must not be empty"
    assert value is not None and str(value).strip() != "", "value must not be empty"

    conn = get_db(db_path)
    existing = conn.execute(
        "SELECT approve_count, value FROM param_prefs WHERE scope = ? AND scope_key = ? AND param = ?",
        (scope, scope_key, param),
    ).fetchone()

    if existing is not None and existing["value"] == value:
        new_count = existing["approve_count"] + 1
    else:
        new_count = 1

    conn.execute(
        """
        INSERT INTO param_prefs (scope, scope_key, param, value, approve_count, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(scope, scope_key, param) DO UPDATE SET
            value = excluded.value, approve_count = excluded.approve_count, updated_at = excluded.updated_at
        """,
        (scope, scope_key, param, value, new_count, clock.now()),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM param_prefs WHERE scope = ? AND scope_key = ? AND param = ?", (scope, scope_key, param)
    ).fetchone()
    conn.close()
    assert row is not None, "param_prefs row missing right after upsert"
    return row_to_dict(row)


def scope_key_for(scope: str, element_key: str | None) -> str:
    """Resolve the scope_key a pref row is stored/looked-up under.

    scope='element' -> element_key itself (a full "role/variant"; both
    parts required — this IS the identity being scoped to). scope='role'
    -> the role: either the role part of a "role/variant" element_key, or
    element_key itself when it's already a bare role ("button", not
    "button/primary") — `elements unapprove --scope role --key button`
    is a legitimate, more direct way to say the same thing a caller would
    otherwise spell as "button/<any variant>". scope='global' -> the
    fixed GLOBAL_SCOPE_KEY, regardless of element_key.

    Always returns the stripped form (never raw, possibly-padded input) —
    approve_element compares this against element["key"]/element["role"]
    from the DB, and that comparison is only meaningful against a
    normalized value.

    ValueError (not assert) for a missing/malformed element_key — this is
    reachable from CLI input (`elements unapprove --scope role` with no
    --key), not just programmer error.
    """
    _assert_scope(scope)
    if scope == "global":
        return GLOBAL_SCOPE_KEY

    if not element_key or not element_key.strip():
        raise ValueError(f"element_key must not be empty for scope={scope!r}: {element_key!r}")
    key = element_key.strip()

    if scope == "element":
        if "/" not in key:
            raise ValueError(f"element_key must be 'role/variant' for scope='element': {element_key!r}")
        role, _, variant = key.partition("/")
        if not role.strip() or not variant.strip():
            raise ValueError(f"element_key must be 'role/variant' for scope='element': {element_key!r}")
        return key

    assert scope == "role", f"unexpected scope after _assert_scope: {scope!r}"
    if "/" not in key:
        return key  # bare role ("button")
    role, _, variant = key.partition("/")
    if not role.strip() or not variant.strip():
        raise ValueError(f"element_key must be a bare role or 'role/variant' for scope='role': {element_key!r}")
    return role.strip()


def delete_pref(scope: str, scope_key: str, param: str, db_path=None) -> dict | None:
    """Remove the exact (scope, scope_key, param) preferred-value row.

    Returns the removed row, or None if no such pref exists. The row's
    approve_count disappears with it — re-approving starts the count over.
    """
    _assert_scope(scope)
    assert scope_key and scope_key.strip(), "scope_key must not be empty"
    assert param and param.strip(), "param must not be empty"

    conn = get_db(db_path)
    row = conn.execute(
        "SELECT * FROM param_prefs WHERE scope = ? AND scope_key = ? AND param = ?",
        (scope, scope_key, param),
    ).fetchone()
    if row is None:
        conn.close()
        return None

    removed = row_to_dict(row)
    conn.execute(
        "DELETE FROM param_prefs WHERE scope = ? AND scope_key = ? AND param = ?",
        (scope, scope_key, param),
    )
    conn.commit()
    conn.close()
    return removed


def approve_element(element_key: str, param: str | None = None, scope: str = "element", db_path=None) -> list[dict]:
    """Promote an element's current param value(s) into param_prefs.

    scope='element' -> scope_key is the element key.
    scope='role'     -> scope_key is the element's role.
    scope='global'   -> scope_key is the fixed GLOBAL_SCOPE_KEY.
    param=None approves every current param on the element.
    """
    _assert_scope(scope)
    element = get_element_by_key(element_key, db_path)
    if element is None:
        raise ValueError(f"Element {element_key!r} not found")

    names = [param] if param is not None else list(element["params"].keys())
    assert names, f"Element {element_key!r} has no params to approve"

    scope_key = scope_key_for(scope, element_key)
    # Paired assertion: scope_key_for derives scope_key from the caller's
    # raw element_key string; element["key"]/element["role"] came from the
    # DB row independently (via get_element_by_key above) — both paths
    # must agree. Comparing against element_key itself here would be
    # tautological (scope_key_for's element-scope branch returns nothing
    # but a stripped element_key), so this compares against the DB's own
    # canonical values instead, which can actually disagree if they ever
    # diverge.
    if scope == "role":
        assert scope_key == element["role"], f"scope_key {scope_key!r} != element role {element['role']!r}"
    elif scope == "element":
        assert scope_key == element["key"], f"scope_key {scope_key!r} != element key {element['key']!r}"

    results = []
    for name in names:
        value = element["params"].get(name)
        if value is None:
            raise ValueError(f"Element {element_key!r} has no current value for param {name!r}")
        results.append(upsert_pref(scope, scope_key, name, value, db_path))

    conn = get_db(db_path)
    conn.execute(
        "UPDATE elements SET approve_count = approve_count + 1, updated_at = ? WHERE id = ?",
        (clock.now(), element["id"]),
    )
    conn.commit()
    conn.close()
    return results


def list_prefs(db_path=None) -> list[dict]:
    """Every preferred value at every scope, ordered by scope (global, role, element), key, param."""
    conn = get_db(db_path)
    rows = conn.execute(
        "SELECT * FROM param_prefs ORDER BY CASE scope WHEN 'global' THEN 0 WHEN 'role' THEN 1 ELSE 2 END, "
        "scope_key, param"
    ).fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def list_global_prefs(db_path=None) -> list[dict]:
    """Return every global-scope preferred param, sorted by param name."""
    conn = get_db(db_path)
    rows = conn.execute("SELECT * FROM param_prefs WHERE scope = 'global' ORDER BY param").fetchall()
    conn.close()
    return [row_to_dict(r) for r in rows]


def resolve_param(element_key: str, role: str, param: str, db_path=None) -> tuple[str, str] | None:
    """Resolve one param's preferred value: element -> role -> global.

    Returns (value, scope) for the first scope with a preference, or None.
    """
    assert element_key and element_key.strip(), "element_key must not be empty"
    assert role and role.strip(), "role must not be empty"
    assert param and param.strip(), "param must not be empty"

    conn = get_db(db_path)
    for scope, scope_key in (("element", element_key), ("role", role), ("global", GLOBAL_SCOPE_KEY)):
        row = conn.execute(
            "SELECT value FROM param_prefs WHERE scope = ? AND scope_key = ? AND param = ?",
            (scope, scope_key, param),
        ).fetchone()
        if row is not None:
            conn.close()
            return row["value"], scope
    conn.close()
    return None


def resolve_all(element_key: str, role: str, db_path=None) -> dict[str, tuple[str, str]]:
    """Resolve preferred values for every param known at any scope relevant to this element.

    Returns {param: (value, scope)}, unioning role-level and global-level
    param names with whatever the element already has set.
    """
    assert element_key and element_key.strip(), "element_key must not be empty"
    assert role and role.strip(), "role must not be empty"

    conn = get_db(db_path)
    rows = conn.execute(
        "SELECT scope, scope_key, param, value FROM param_prefs WHERE (scope = 'element' AND scope_key = ?) "
        "OR (scope = 'role' AND scope_key = ?) OR (scope = 'global' AND scope_key = ?)",
        (element_key, role, GLOBAL_SCOPE_KEY),
    ).fetchall()
    conn.close()

    by_param: dict[str, dict[str, str]] = {}
    for row in rows:
        by_param.setdefault(row["param"], {})[row["scope"]] = row["value"]

    resolved: dict[str, tuple[str, str]] = {}
    for param, by_scope in by_param.items():
        for scope in ("element", "role", "global"):
            if scope in by_scope:
                resolved[param] = (by_scope[scope], scope)
                break
    return resolved


def diff_current_vs_preferred(element_id: int, db_path=None) -> list[dict]:
    """For each current param on an element, compare against its resolved preference.

    Returns a list of {param, current, preferred, scope, drifted} — surfaced
    by `drift elements show`.
    """
    element = get_element_by_id(element_id, db_path)
    if element is None:
        raise ValueError(f"Element {element_id} not found")

    resolved = resolve_all(element["key"], element["role"], db_path)
    rows = []
    all_params = set(element["params"]) | set(resolved)
    for param in sorted(all_params):
        current = element["params"].get(param)
        pref = resolved.get(param)
        preferred_value = pref[0] if pref else None
        preferred_scope = pref[1] if pref else None
        rows.append({
            "param": param,
            "current": current,
            "preferred": preferred_value,
            "scope": preferred_scope,
            "drifted": current is not None and preferred_value is not None and current != preferred_value,
        })
    return rows


def review_state(diff_rows: list[dict]) -> str:
    """'approved' | 'drifted' | 'proposed' for one element's diff rows."""
    rows = [r for r in diff_rows if r["current"] is not None]
    if not rows:
        return "proposed"
    if any(r["drifted"] for r in rows):
        return "drifted"
    if any(r["preferred"] is None for r in rows):
        return "proposed"
    return "approved"

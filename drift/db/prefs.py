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

    scope_key = {
        "element": element_key,
        "role": element["role"],
        "global": GLOBAL_SCOPE_KEY,
    }[scope]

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

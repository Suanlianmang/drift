"""
server/api.py — pure API layer: handle(method, path, query, body) -> (status, headers, body).

No socket dependency — testable by calling handle() directly. server/app.py
is the only place that touches an actual socket; it decodes/encodes bytes
and calls this module.
"""

import json
import re

from drift import paths
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import variants as variants_db
from drift.db import deltas as deltas_db
from drift.db import prefs as prefs_db
from drift.db import colors as colors_db
from drift.db import quality as quality_db
from drift.db import positions as positions_db
from drift.db import screen_types as screen_types_db

Response = tuple[int, dict, bytes]

# ---------------------------------------------------------------------------
# In-memory measurement token store (P4/P6 bbox handoff).
# Deliberately not a DB table: it's a short-lived handoff between two Chrome
# passes in the same `screenshot --element` invocation, never persisted.
# ---------------------------------------------------------------------------

_measurements: dict[str, dict] = {}
_MEASUREMENTS_MAX = 256  # a long-lived server must not accumulate this unbounded

# elements.css cache, keyed on a DB-derived stamp rather than an in-process
# flag. drift elements set/approve/fork and the scanner all write params via
# db/elements.py's set_param from CLI processes separate from any running
# server — an in-process "dirty" flag never sees those writes, so the server
# would keep serving a stale stylesheet forever.
#
# The stamp is a content fingerprint, not MAX(updated_at): a plain max-
# timestamp missed a DELETE (elements unset/unapprove drop a row without
# bumping any updated_at the MAX would see) and missed two writes landing in
# the same wall-clock second (updated_at is second-precision). Counting rows
# plus concatenating every row's own values catches both — its only failure
# mode is an unnecessary cache miss (recomputing when nothing changed),
# never a stale hit.
#
# Keyed by resolved db_path, not a single shared {"stamp","css"} pair: one
# long-lived process (tests, or any future multi-project server) calling
# generate_elements_css for more than one DB would otherwise have every DB
# but the last one fight over the same cache slot, each invalidating the
# other's entry on every call.
_elements_css_cache: dict[str, dict[str, str]] = {}


def _cache_key(db_path) -> str:
    """Resolve db_path to the exact string db/__init__.get_db() would use
    as its default, so a caller passing None and a caller passing the
    literal default path share one cache entry instead of two."""
    return str(db_path) if db_path is not None else str(paths.DB_PATH)


def _elements_css_stamp(db_path=None) -> str:
    """Return a content fingerprint of elements/element_params/param_prefs.

    Empty DB still returns a non-empty string ("0:0||"), so
    generate_elements_css's `stamp and stamp == cache["stamp"]` truthiness
    check keeps working.
    """
    from drift.db import get_db

    conn = get_db(db_path)
    row = conn.execute(
        "SELECT "
        "  (SELECT COUNT(*) || ':' || IFNULL(MAX(id), 0) FROM elements) || '|' || "
        "  IFNULL((SELECT group_concat(x, ',') FROM "
        "    (SELECT id || '=' || name || '=' || value AS x FROM element_params ORDER BY id)), '') || '|' || "
        "  IFNULL((SELECT group_concat(x, ',') FROM "
        "    (SELECT id || '=' || value AS x FROM param_prefs ORDER BY id)), '') "
        "AS stamp"
    ).fetchone()
    conn.close()
    assert row is not None, "stamp query must always return one row"
    return row["stamp"] or ""


def _json_response(data, status: int = 200) -> Response:
    body = json.dumps(data).encode("utf-8")
    return status, {"Content-Type": "application/json"}, body


def _error(message: str, status: int = 400) -> Response:
    return _json_response({"error": message}, status)


def _parse_body(body: bytes) -> dict:
    if not body:
        return {}
    try:
        parsed = json.loads(body)
    except ValueError:
        raise ValueError("body must be valid JSON") from None
    if not isinstance(parsed, dict):
        raise ValueError("body must be a JSON object")
    return parsed


def _parse_limit(query: dict) -> int | None:
    if not query.get("limit"):
        return None
    try:
        limit = int(query["limit"][0])
    except ValueError:
        raise ValueError("limit must be a positive integer") from None
    if limit < 1:
        raise ValueError("limit must be a positive integer")
    return limit


# ---------------------------------------------------------------------------
# Route table: (method, compiled_regex, handler)
# handler(match, query, data, db_path) -> Response
# ---------------------------------------------------------------------------

_RE_ENTITY_LIST = re.compile(r"^/api/(screens|components|flows)$")
_RE_ENTITY_ITEM = re.compile(r"^/api/(screens|components|flows)/(\d+)$")
_RE_SCREEN_PARENT = re.compile(r"^/api/screens/(\d+)/parent$")
_RE_ENTITY_VARIANTS = re.compile(r"^/api/(screens|components|flows)/(\d+)/variants$")
_RE_VARIANT_SELECT = re.compile(r"^/api/variants/(\d+)/select$")
_RE_VARIANT_ITEM = re.compile(r"^/api/variants/(\d+)$")
_RE_COMPONENT_LINK = re.compile(r"^/api/components/(\d+)/link-screen$")
_RE_FLOW_LINK = re.compile(r"^/api/flows/(\d+)/link-screen$")
_RE_ENTITY_POSITIONS = re.compile(r"^/api/(screens|components)/(\d+)/positions$")
_RE_ENTITY_DELTAS = re.compile(r"^/api/(screens|components|flows)/(\d+)/deltas$")

_RE_ELEMENTS = re.compile(r"^/api/elements$")
_RE_ELEMENT_ITEM = re.compile(r"^/api/elements/(\d+)$")
_RE_ELEMENT_PARAMS = re.compile(r"^/api/elements/(\d+)/params$")
_RE_ELEMENT_APPROVE = re.compile(r"^/api/elements/(\d+)/approve$")
_RE_ELEMENT_FORK = re.compile(r"^/api/elements/(\d+)/fork$")
_RE_ELEMENT_USAGE = re.compile(r"^/api/elements/(\d+)/usage$")

_RE_MEASURE = re.compile(r"^/api/measure/([a-zA-Z0-9]+)$")
_RE_COLOR_COMBOS = re.compile(r"^/api/colors/combos$")

_SINGULAR = {"screens": "screen", "components": "component", "flows": "flow"}


def handle(method: str, path: str, query: dict, body: bytes, db_path=None) -> Response:
    """Dispatch one request. Pure aside from the DB and the in-memory measure
    store — no socket, no global HTTP state."""
    assert method in {"GET", "POST", "PUT", "PATCH", "DELETE"}, f"Unsupported method: {method!r}"
    assert path.startswith("/"), f"path must start with '/': {path!r}"

    try:
        data = _parse_body(body) if method in {"POST", "PUT", "PATCH", "DELETE"} else {}
    except ValueError as exc:
        return _error(str(exc))

    if method == "GET" and path == "/api/status":
        return _json_response({"status": "ok"})

    match = _RE_ENTITY_LIST.match(path)
    if match:
        entity_type = _SINGULAR[match.group(1)]
        if method == "GET":
            return _json_response(entities_db.list_entities(entity_type, db_path))
        if method == "POST":
            return _create_entity(entity_type, data, db_path)

    match = _RE_ENTITY_ITEM.match(path)
    if match:
        entity_type = _SINGULAR[match.group(1)]
        entity_id = int(match.group(2))
        if method == "GET":
            entity = entities_db.get_entity(entity_type, entity_id, db_path)
            return _json_response(entity) if entity else _error(f"{entity_type} {entity_id} not found", 404)
        if method == "PUT":
            return _update_entity(entity_type, entity_id, data, db_path)
        if method == "DELETE":
            deleted = entities_db.delete_entity(entity_type, entity_id, db_path)
            return _json_response({"deleted": True}) if deleted else _error("not found", 404)

    match = _RE_SCREEN_PARENT.match(path)
    if match and method == "PUT":
        return _set_screen_parent(int(match.group(1)), data, db_path)

    match = _RE_ENTITY_VARIANTS.match(path)
    if match:
        entity_type = _SINGULAR[match.group(1)]
        entity_id = int(match.group(2))
        if method == "POST":
            return _create_variant(entity_type, entity_id, data, db_path)

    match = _RE_VARIANT_SELECT.match(path)
    if match and method == "PUT":
        entity = variants_db.select_variant(int(match.group(1)), db_path)
        return _json_response(entity) if entity else _error("variant not found", 404)

    match = _RE_VARIANT_ITEM.match(path)
    if match:
        variant_id = int(match.group(1))
        if method == "PATCH":
            return _update_variant(variant_id, data, db_path)
        if method == "DELETE":
            deleted = variants_db.delete_variant(variant_id, db_path)
            return _json_response({"deleted": True}) if deleted else _error("not found", 404)

    match = _RE_COMPONENT_LINK.match(path)
    if match:
        return _link_unlink(method, "component", int(match.group(1)), data, db_path)

    match = _RE_FLOW_LINK.match(path)
    if match:
        return _link_unlink(method, "flow", int(match.group(1)), data, db_path)

    match = _RE_ENTITY_POSITIONS.match(path)
    if match:
        entity_type = _SINGULAR[match.group(1)]
        entity_id = int(match.group(2))
        if method == "PUT":
            return _save_positions(entity_type, entity_id, data, db_path)
        if method == "DELETE":
            if not positions_db.clear_positions(entity_type, entity_id, db_path):
                return _error("not found", 404)
            return _json_response(entities_db.get_entity(entity_type, entity_id, db_path))

    match = _RE_ENTITY_DELTAS.match(path)
    if match:
        entity_type = _SINGULAR[match.group(1)]
        entity_id = int(match.group(2))
        if method == "GET":
            return _json_response(deltas_db.list_deltas(entity_type, entity_id, db_path=db_path))
        if method == "POST":
            return _add_delta(entity_type, entity_id, data, db_path)

    if _RE_ELEMENTS.match(path):
        if method == "GET":
            return _json_response([_with_review(e, db_path) for e in elements_db.list_elements(db_path)])
        if method == "POST":
            return _create_element(data, db_path)

    match = _RE_ELEMENT_ITEM.match(path)
    if match:
        element_id = int(match.group(1))
        if method == "GET":
            element = elements_db.get_element_by_id(element_id, db_path)
            return _json_response(_with_review(element, db_path)) if element else _error("element not found", 404)
        if method == "DELETE":
            deleted = elements_db.delete_element(element_id, db_path)
            return _json_response({"deleted": True}) if deleted else _error("not found", 404)

    match = _RE_ELEMENT_PARAMS.match(path)
    if match and method == "PATCH":
        return _patch_element_params(int(match.group(1)), data, db_path)

    match = _RE_ELEMENT_APPROVE.match(path)
    if match and method == "POST":
        return _approve_element(int(match.group(1)), data, db_path)

    match = _RE_ELEMENT_FORK.match(path)
    if match and method == "POST":
        return _fork_element(int(match.group(1)), data, db_path)

    match = _RE_ELEMENT_USAGE.match(path)
    if match and method == "GET":
        return _json_response(elements_db.list_usage(int(match.group(1)), db_path))

    match = _RE_MEASURE.match(path)
    if match:
        token = match.group(1)
        if method == "POST":
            if token not in _measurements and len(_measurements) >= _MEASUREMENTS_MAX:
                oldest_token = next(iter(_measurements))
                del _measurements[oldest_token]
            _measurements[token] = data
            return _json_response({"stored": True})
        if method == "GET":
            result = _measurements.get(token)
            return _json_response(result) if result is not None else _error("no measurement yet", 404)

    if path == "/api/screen-types" and method == "GET":
        return _json_response(screen_types_db.list_types(db_path))

    if _RE_COLOR_COMBOS.match(path) and method == "GET":
        try:
            limit = _parse_limit(query)
        except ValueError as exc:
            return _error(str(exc))
        return _json_response(colors_db.list_combos(db_path, limit=limit))

    return _error("not found", 404)


# ---------------------------------------------------------------------------
# Handlers with non-trivial bodies
# ---------------------------------------------------------------------------

def _body_screen_type(entity_type: str, data: dict, db_path) -> int | None:
    """Screen type id for a new variant from the body's optional "screen_type" name. ValueError when invalid."""
    name = data.get("screen_type")
    if entity_type != "screen":
        if name is not None:
            raise ValueError("screen_type is for screen variants only.")
        return None
    if name is not None and not isinstance(name, str):
        raise ValueError("screen_type must be a screen type name.")
    return screen_types_db.resolve(name, db_path)


def _create_entity(entity_type: str, data: dict, db_path) -> Response:
    name = data.get("name", "")
    first_file = data.get("file")
    screen_type_id = None
    if first_file:
        try:
            screen_type_id = _body_screen_type(entity_type, data, db_path)
        except ValueError as exc:
            return _error(str(exc))
    try:
        entity = entities_db.create_entity(entity_type, name, data.get("description"), data.get("usage"), db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))

    if first_file:
        try:
            variant = variants_db.create_variant(entity_type, entity["id"], first_file, label="v1", db_path=db_path,
                                                 screen_type_id=screen_type_id)
            variants_db.select_variant(variant["id"], db_path)
            entity = entities_db.get_entity(entity_type, entity["id"], db_path)
        except (ValueError, AssertionError) as exc:
            return _error(str(exc))
    return _json_response(entity, 201)


def _update_entity(entity_type: str, entity_id: int, data: dict, db_path) -> Response:
    fields = dict(data)
    force = bool(fields.pop("force", False))
    if not fields:
        return _error("No fields provided")
    if fields.get("status") == "finalised" and not force:
        if entities_db.get_entity(entity_type, entity_id, db_path) is None:
            return _error("not found", 404)
        all_done, pending = quality_db.checklist_complete(entity_type, entity_id, db_path)
        if not all_done:
            message = (
                f"{entity_type} #{entity_id} has pending checklist items: "
                f"{', '.join(pending)}. Pass force to finalise anyway."
            )
            return _json_response({"error": message, "pending": pending}, 400)
    try:
        result = entities_db.update_entity(entity_type, entity_id, db_path, **fields)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(result) if result else _error("not found", 404)


def _set_screen_parent(screen_id: int, data: dict, db_path) -> Response:
    parent_id = data.get("parent_id")
    if parent_id is not None and (not isinstance(parent_id, int) or parent_id <= 0):
        return _error("parent_id must be a positive integer or null")
    try:
        result = entities_db.set_screen_parent(screen_id, parent_id, db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(result) if result else _error("not found", 404)


def _create_variant(entity_type: str, entity_id: int, data: dict, db_path) -> Response:
    try:
        screen_type_id = _body_screen_type(entity_type, data, db_path)
        variant = variants_db.create_variant(
            entity_type, entity_id, data.get("file", ""), data.get("label"),
            data.get("ui_description"), data.get("notes"), data.get("rationale"), db_path,
            screen_type_id=screen_type_id,
        )
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(variant, 201)


def _position_rows(data: dict) -> list[tuple[int, float, float]]:
    items = data.get("positions")
    if not isinstance(items, list):
        raise ValueError("positions must be a list")
    rows = []
    for item in items:
        if not isinstance(item, dict) or not {"variant_id", "x", "y"} <= item.keys():
            raise ValueError("each position needs variant_id, x and y")
        vid = item["variant_id"]
        if not isinstance(vid, int) or isinstance(vid, bool) or vid <= 0:
            raise ValueError("variant_id must be a positive integer")
        rows.append((vid, item["x"], item["y"]))
    return rows


def _save_positions(entity_type: str, entity_id: int, data: dict, db_path) -> Response:
    try:
        saved = positions_db.save_positions(entity_type, entity_id, _position_rows(data), db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    if not saved:
        return _error("not found", 404)
    return _json_response(entities_db.get_entity(entity_type, entity_id, db_path))


_VARIANT_ALLOWED_FIELDS = {"label", "ui_description", "notes", "rationale", "flag", "flag_reason"}


def _update_variant(variant_id: int, data: dict, db_path) -> Response:
    clean = {k: v for k, v in data.items() if k in _VARIANT_ALLOWED_FIELDS}
    if not clean:
        return _error("No allowed fields")
    try:
        result = variants_db.update_variant(variant_id, db_path, **clean)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(result) if result else _error("not found", 404)


def _link_unlink(method: str, kind: str, entity_id: int, data: dict, db_path) -> Response:
    screen_id = data.get("screen_id")
    if not isinstance(screen_id, int) or screen_id <= 0:
        return _error("screen_id must be a positive integer")
    link_fn = entities_db.link_component_screen if kind == "component" else entities_db.link_flow_screen
    unlink_fn = entities_db.unlink_component_screen if kind == "component" else entities_db.unlink_flow_screen
    try:
        if method == "POST":
            link_fn(entity_id, screen_id, db_path)
            return _json_response({"linked": True})
        if method == "DELETE":
            removed = unlink_fn(entity_id, screen_id, db_path)
            return _json_response({"deleted": removed})
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _error("method not supported", 405)


def _add_delta(entity_type: str, entity_id: int, data: dict, db_path) -> Response:
    try:
        delta = deltas_db.add_delta(
            entity_type=entity_type, entity_id=entity_id, type=data.get("type", "other"),
            target=data.get("target"), from_val=data.get("from_val"), to_val=data.get("to_val"),
            reason=data.get("reason"), variant_id=data.get("variant_id"),
            outcome_type=data.get("outcome_type"), db_path=db_path,
        )
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(delta, 201)


def _create_element(data: dict, db_path) -> Response:
    role = data.get("role", "")
    variant = data.get("variant", "")
    try:
        element = elements_db.create_element(role, variant, db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(element, 201)


def _patch_element_params(element_id: int, data: dict, db_path) -> Response:
    if not data:
        return _error("No params provided")
    try:
        result = None
        for name, value in data.items():
            result = elements_db.set_param(element_id, name, value, source="set", db_path=db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(result)


def _approve_element(element_id: int, data: dict, db_path) -> Response:
    element = elements_db.get_element_by_id(element_id, db_path)
    if element is None:
        return _error("element not found", 404)
    scope = data.get("scope", "element")
    param = data.get("param")
    try:
        result = prefs_db.approve_element(element["key"], param, scope, db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(result)


def _fork_element(element_id: int, data: dict, db_path) -> Response:
    element = elements_db.get_element_by_id(element_id, db_path)
    if element is None:
        return _error("element not found", 404)
    variant = data.get("variant", "")
    reason = data.get("reason", "")
    try:
        resolved = prefs_db.resolve_all(element["key"], element["role"], db_path)
        resolved_values = {k: v[0] for k, v in resolved.items()}
        result = elements_db.fork_element(element["key"], variant, reason, resolved_values, db_path)
    except (ValueError, AssertionError) as exc:
        return _error(str(exc))
    return _json_response(result, 201)


def _with_review(element: dict, db_path=None) -> dict:
    """The element plus its preferred-value diff rows and review state."""
    diff = prefs_db.diff_current_vs_preferred(element["id"], db_path)
    return {**element, "diff": diff, "state": prefs_db.review_state(diff)}


# ---------------------------------------------------------------------------
# elements.css generation
# ---------------------------------------------------------------------------

def _escape_css_selector(value: str) -> str:
    """Escape a value for safe interpolation inside a CSS attribute-selector
    string, e.g. [data-drift="VALUE"].

    Defense in depth: db/elements.py's _make_key already restricts role and
    variant to a safe charset, so a crafted key should never reach here —
    but generation must not rely on that invariant blindly.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "").replace("\r", "")


def generate_elements_css(db_path=None, use_cache: bool = True) -> str:
    """Generate the aggregate stylesheet: one [data-drift="key"] block per element.

    Each element's declarations are its live params (element_params) merged
    over the resolved role/global preference cascade (param_prefs) — live
    values win on conflict, so approving a value at role/global scope
    propagates to every element that hasn't explicitly overridden it, with
    no per-element edit required.
    """
    cache = _elements_css_cache.setdefault(_cache_key(db_path), {"stamp": "", "css": ""})
    stamp = _elements_css_stamp(db_path)
    if use_cache and stamp and stamp == cache["stamp"]:
        return cache["css"]

    blocks = []
    for element in elements_db.list_elements(db_path):
        resolved = prefs_db.resolve_all(element["key"], element["role"], db_path)
        merged = {name: value for name, (value, scope) in resolved.items()}
        merged.update(element["params"])
        if not merged:
            continue
        declarations = "\n".join(f"  --{name}: {value};" for name, value in sorted(merged.items()))
        blocks.append(f'[data-drift="{_escape_css_selector(element["key"])}"] {{\n{declarations}\n}}')

    css = "\n\n".join(blocks) + ("\n" if blocks else "")
    if use_cache:
        cache["stamp"] = stamp
        cache["css"] = css
    return css

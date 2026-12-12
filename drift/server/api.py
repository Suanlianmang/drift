"""
server/api.py — JSON API as Starlette routes (`ROUTES`). Handlers call the
db/ modules directly; server/app.py mounts ROUTES and adds the SSE
broadcast after successful mutations.
"""

import json
import sqlite3

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from drift import flows as flow_view
from drift import paths
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import flows as flows_db
from drift.db import variants as variants_db
from drift.db import deltas as deltas_db
from drift.db import prefs as prefs_db
from drift.db import positions as positions_db
from drift.db import screen_types as screen_types_db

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



def _json_response(data, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status)


def _error(message: str, status: int = 400) -> JSONResponse:
    return _json_response({"error": message}, status)


async def _body(request: Request) -> dict:
    """The JSON object body ({} when empty). 400 when it is not a JSON object."""
    raw = await request.body()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "body must be valid JSON") from None
    if not isinstance(parsed, dict):
        raise HTTPException(400, "body must be a JSON object")
    return parsed


_SINGULAR = {"screens": "screen", "components": "component", "flows": "flow"}


def _kind(request: Request, allowed=("screens", "components", "flows")) -> str:
    """Singular entity type from the {kind} path param; 404 for anything else."""
    kind = request.path_params["kind"]
    if kind not in allowed:
        raise HTTPException(404, "not found")
    return _SINGULAR[kind]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

async def status(_request: Request) -> JSONResponse:
    return _json_response({"status": "ok"})


async def list_entities(request: Request) -> JSONResponse:
    return _json_response(entities_db.list_entities(_kind(request), None))


async def set_list_order(request: Request) -> JSONResponse:
    return _set_list_order(_kind(request), await _body(request), None)


async def create_entity(request: Request) -> JSONResponse:
    return _create_entity(_kind(request), await _body(request), None)


async def get_entity(request: Request) -> JSONResponse:
    entity_type, entity_id = _kind(request), request.path_params["id"]
    entity = entities_db.get_entity(entity_type, entity_id, None)
    if entity and entity_type == "flow":
        entity = flow_view.checked(entity)
    return _json_response(entity) if entity else _error(f"{entity_type} {entity_id} not found", 404)


async def update_entity(request: Request) -> JSONResponse:
    return _update_entity(_kind(request), request.path_params["id"], await _body(request), None)


async def delete_entity(request: Request) -> JSONResponse:
    deleted = entities_db.delete_entity(_kind(request), request.path_params["id"], None)
    return _json_response({"deleted": True}) if deleted else _error("not found", 404)


async def set_screen_parent(request: Request) -> JSONResponse:
    return _set_screen_parent(request.path_params["id"], await _body(request), None)


async def create_variant(request: Request) -> JSONResponse:
    kind = _kind(request, ("screens", "components"))
    return _create_variant(kind, request.path_params["id"], await _body(request), None)


async def select_variant(request: Request) -> JSONResponse:
    entity = variants_db.select_variant(request.path_params["id"], None)
    return _json_response(entity) if entity else _error("variant not found", 404)


async def update_variant(request: Request) -> JSONResponse:
    return _update_variant(request.path_params["id"], await _body(request), None)


async def delete_variant(request: Request) -> JSONResponse:
    deleted = variants_db.delete_variant(request.path_params["id"], None)
    return _json_response({"deleted": True}) if deleted else _error("not found", 404)


async def link_screen(request: Request) -> JSONResponse:
    _kind(request, ("components",))
    return _link_unlink(request.method, request.path_params["id"], await _body(request), None)


def _flow_result(flow_id: int, extra: dict | None = None) -> JSONResponse:
    """The flow as GET /api/flows/{id} returns it, after a graph write."""
    entity = entities_db.get_entity("flow", flow_id, None)
    if entity is None:
        return _error("not found", 404)
    return _json_response({**flow_view.checked(entity), **(extra or {})})


def _int_field(data: dict, key: str, required: bool = True) -> int | None:
    value = data.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{key} must be a positive integer")
    return value


async def add_flow_step(request: Request) -> JSONResponse:
    flow_id, data = request.path_params["id"], await _body(request)
    try:
        made = flows_db.add_step(flow_id, _int_field(data, "screen_id"), after=_int_field(data, "after", False),
                                 label=data.get("label"), link=data.get("link", True) is not False)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _flow_result(flow_id, {"step_id": made["step_id"]})


async def edit_flow_step(request: Request) -> JSONResponse:
    flow_id, step_id = request.path_params["id"], request.path_params["step"]
    try:
        if request.method == "DELETE":
            flows_db.remove_step(step_id, in_flow=flow_id)
        else:
            data = await _body(request)
            position = data.get("position")
            if not isinstance(position, int) or isinstance(position, bool):
                raise ValueError("position must be an integer")
            flows_db.move_step(step_id, position, in_flow=flow_id)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _flow_result(flow_id)


async def add_flow_edge(request: Request) -> JSONResponse:
    flow_id, data = request.path_params["id"], await _body(request)
    try:
        flows_db.add_edge(_int_field(data, "from_step"), _int_field(data, "to_step"), data.get("label"), in_flow=flow_id)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _flow_result(flow_id)


async def edit_flow_edge(request: Request) -> JSONResponse:
    flow_id, edge_id = request.path_params["id"], request.path_params["edge"]
    try:
        if request.method == "DELETE":
            flows_db.remove_edge(edge_id, in_flow=flow_id)
        else:
            flows_db.set_edge_label(edge_id, (await _body(request)).get("label"), in_flow=flow_id)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _flow_result(flow_id)


async def save_positions(request: Request) -> JSONResponse:
    kind = _kind(request, ("screens", "components"))
    return _save_positions(kind, request.path_params["id"], await _body(request), None)


async def clear_positions(request: Request) -> JSONResponse:
    kind, entity_id = _kind(request, ("screens", "components")), request.path_params["id"]
    if not positions_db.clear_positions(kind, entity_id, None):
        return _error("not found", 404)
    return _json_response(entities_db.get_entity(kind, entity_id, None))


async def list_deltas(request: Request) -> JSONResponse:
    return _json_response(deltas_db.list_deltas(_kind(request), request.path_params["id"], db_path=None))


async def add_delta(request: Request) -> JSONResponse:
    return _add_delta(_kind(request), request.path_params["id"], await _body(request), None)


async def list_elements(_request: Request) -> JSONResponse:
    usage = _usage_by_element(elements_db.list_all_usage(None))
    return _json_response([{**_with_review(e), "usage": usage.get(e["id"], [])} for e in elements_db.list_elements(None)])


async def create_element(request: Request) -> JSONResponse:
    return _create_element(await _body(request), None)


async def get_element(request: Request) -> JSONResponse:
    element = elements_db.get_element_by_id(request.path_params["id"], None)
    return _json_response(_with_review(element)) if element else _error("element not found", 404)


async def delete_element(request: Request) -> JSONResponse:
    deleted = elements_db.delete_element(request.path_params["id"], None)
    return _json_response({"deleted": True}) if deleted else _error("not found", 404)


async def patch_element_params(request: Request) -> JSONResponse:
    return _patch_element_params(request.path_params["id"], await _body(request), None)


async def approve_element(request: Request) -> JSONResponse:
    return _approve_element(request.path_params["id"], await _body(request), None)


async def fork_element(request: Request) -> JSONResponse:
    return _fork_element(request.path_params["id"], await _body(request), None)


async def element_usage(request: Request) -> JSONResponse:
    return _json_response(_named_usage(elements_db.list_usage(request.path_params["id"], None)))


async def element_history(request: Request) -> JSONResponse:
    return _json_response(elements_db.param_history(request.path_params["id"], None, None))


async def unset_element_param(request: Request) -> JSONResponse:
    try:
        removed = elements_db.unset_param(request.path_params["id"], request.path_params["name"], None)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc), 404)
    return _json_response(removed) if removed else _error("no such param", 404)


async def list_prefs(_request: Request) -> JSONResponse:
    return _json_response(prefs_db.list_prefs(None))


async def delete_pref(request: Request) -> JSONResponse:
    data = await _body(request)
    scope = data.get("scope", "")
    param = data.get("param", "")
    try:
        if scope not in prefs_db.VALID_SCOPES:
            raise ValueError(f"scope must be one of {', '.join(prefs_db.VALID_SCOPES)}")
        removed = prefs_db.delete_pref(scope, prefs_db.scope_key_for(scope, data.get("key")), param, None)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(removed) if removed else _error("no such preferred value", 404)


async def list_screen_types(_request: Request) -> JSONResponse:
    return _json_response(screen_types_db.list_types(None))


# Specific paths before the /api/{kind} ones, which would match them too.
ROUTES = [
    Route("/api/status", status, methods=["GET"]),
    Route("/api/screen-types", list_screen_types, methods=["GET"]),
    Route("/api/elements", list_elements, methods=["GET"]),
    Route("/api/elements", create_element, methods=["POST"]),
    Route("/api/elements/{id:int}", get_element, methods=["GET"]),
    Route("/api/elements/{id:int}", delete_element, methods=["DELETE"]),
    Route("/api/elements/{id:int}/params", patch_element_params, methods=["PATCH"]),
    Route("/api/elements/{id:int}/approve", approve_element, methods=["POST"]),
    Route("/api/elements/{id:int}/fork", fork_element, methods=["POST"]),
    Route("/api/elements/{id:int}/usage", element_usage, methods=["GET"]),
    Route("/api/elements/{id:int}/history", element_history, methods=["GET"]),
    Route("/api/elements/{id:int}/params/{name}", unset_element_param, methods=["DELETE"]),
    Route("/api/elements/prefs", list_prefs, methods=["GET"]),
    Route("/api/elements/prefs", delete_pref, methods=["DELETE"]),
    Route("/api/variants/{id:int}/select", select_variant, methods=["PUT"]),
    Route("/api/variants/{id:int}", update_variant, methods=["PATCH"]),
    Route("/api/variants/{id:int}", delete_variant, methods=["DELETE"]),
    Route("/api/screens/{id:int}/parent", set_screen_parent, methods=["PUT"]),
    Route("/api/flows/{id:int}/steps", add_flow_step, methods=["POST"]),
    Route("/api/flows/{id:int}/steps/{step:int}", edit_flow_step, methods=["PUT", "DELETE"]),
    Route("/api/flows/{id:int}/edges", add_flow_edge, methods=["POST"]),
    Route("/api/flows/{id:int}/edges/{edge:int}", edit_flow_edge, methods=["PUT", "DELETE"]),
    Route("/api/{kind}/order", set_list_order, methods=["PUT"]),
    Route("/api/{kind}", list_entities, methods=["GET"]),
    Route("/api/{kind}", create_entity, methods=["POST"]),
    Route("/api/{kind}/{id:int}", get_entity, methods=["GET"]),
    Route("/api/{kind}/{id:int}", update_entity, methods=["PUT"]),
    Route("/api/{kind}/{id:int}", delete_entity, methods=["DELETE"]),
    Route("/api/{kind}/{id:int}/variants", create_variant, methods=["POST"]),
    Route("/api/{kind}/{id:int}/link-screen", link_screen, methods=["POST", "DELETE"]),
    Route("/api/{kind}/{id:int}/positions", save_positions, methods=["PUT"]),
    Route("/api/{kind}/{id:int}/positions", clear_positions, methods=["DELETE"]),
    Route("/api/{kind}/{id:int}/deltas", list_deltas, methods=["GET"]),
    Route("/api/{kind}/{id:int}/deltas", add_delta, methods=["POST"]),
]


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


def _create_entity(entity_type: str, data: dict, db_path) -> JSONResponse:
    name = data.get("name", "")
    first_file = data.get("file")
    if first_file and entity_type == "flow":
        return _error("flows have no files: add steps instead")
    screen_type_id = None
    if first_file:
        try:
            screen_type_id = _body_screen_type(entity_type, data, db_path)
        except ValueError as exc:
            return _error(str(exc))
    try:
        entity = entities_db.create_entity(entity_type, name, data.get("description"), data.get("usage"), db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))

    if first_file:
        try:
            variant = variants_db.create_variant(entity_type, entity["id"], first_file, label="v1", db_path=db_path,
                                                 screen_type_id=screen_type_id)
            variants_db.select_variant(variant["id"], db_path)
            entity = entities_db.get_entity(entity_type, entity["id"], db_path)
        except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
            return _error(str(exc))
    return _json_response(entity, 201)


def _update_entity(entity_type: str, entity_id: int, data: dict, db_path) -> JSONResponse:
    fields = dict(data)
    fields.pop("force", None)
    if not fields:
        return _error("No fields provided")
    try:
        result = entities_db.update_entity(entity_type, entity_id, db_path, **fields)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(result) if result else _error("not found", 404)


def _set_screen_parent(screen_id: int, data: dict, db_path) -> JSONResponse:
    parent_id = data.get("parent_id")
    if parent_id is not None and (not isinstance(parent_id, int) or parent_id <= 0):
        return _error("parent_id must be a positive integer or null")
    try:
        result = entities_db.set_screen_parent(screen_id, parent_id, db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(result) if result else _error("not found", 404)


def _create_variant(entity_type: str, entity_id: int, data: dict, db_path) -> JSONResponse:
    try:
        screen_type_id = _body_screen_type(entity_type, data, db_path)
        variant = variants_db.create_variant(
            entity_type, entity_id, data.get("file", ""), data.get("label"),
            data.get("ui_description"), data.get("notes"), data.get("rationale"), db_path,
            screen_type_id=screen_type_id,
        )
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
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


def _set_list_order(entity_type: str, data: dict, db_path) -> JSONResponse:
    ids = data.get("ids")
    if not isinstance(ids, list):
        return _error("ids must be a list")
    try:
        entities_db.set_list_order(entity_type, ids, db_path)
    except ValueError as exc:
        return _error(str(exc))
    return _json_response({"ok": True})


def _save_positions(entity_type: str, entity_id: int, data: dict, db_path) -> JSONResponse:
    try:
        saved = positions_db.save_positions(entity_type, entity_id, _position_rows(data), db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    if not saved:
        return _error("not found", 404)
    return _json_response(entities_db.get_entity(entity_type, entity_id, db_path))


_VARIANT_ALLOWED_FIELDS = {"label", "ui_description", "notes", "rationale", "flag", "flag_reason"}


def _update_variant(variant_id: int, data: dict, db_path) -> JSONResponse:
    clean = {k: v for k, v in data.items() if k in _VARIANT_ALLOWED_FIELDS}
    if not clean:
        return _error("No allowed fields")
    try:
        result = variants_db.update_variant(variant_id, db_path, **clean)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(result) if result else _error("not found", 404)


def _link_unlink(method: str, entity_id: int, data: dict, db_path) -> JSONResponse:
    screen_id = data.get("screen_id")
    if not isinstance(screen_id, int) or screen_id <= 0:
        return _error("screen_id must be a positive integer")
    try:
        if method == "POST":
            entities_db.link_component_screen(entity_id, screen_id, db_path)
            return _json_response({"linked": True})
        if method == "DELETE":
            removed = entities_db.unlink_component_screen(entity_id, screen_id, db_path)
            return _json_response({"deleted": removed})
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _error("method not supported", 405)


def _add_delta(entity_type: str, entity_id: int, data: dict, db_path) -> JSONResponse:
    try:
        delta = deltas_db.add_delta(
            entity_type=entity_type, entity_id=entity_id, type=data.get("type", "other"),
            target=data.get("target"), from_val=data.get("from_val"), to_val=data.get("to_val"),
            reason=data.get("reason"), variant_id=data.get("variant_id"),
            outcome_type=data.get("outcome_type"), db_path=db_path,
        )
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(delta, 201)


def _create_element(data: dict, db_path) -> JSONResponse:
    role = data.get("role", "")
    variant = data.get("variant", "")
    try:
        element = elements_db.create_element(role, variant, db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(element, 201)


def _patch_element_params(element_id: int, data: dict, db_path) -> JSONResponse:
    if not data:
        return _error("No params provided")
    try:
        result = None
        for name, value in data.items():
            result = elements_db.set_param(element_id, name, value, source="set", db_path=db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(result)


def _approve_element(element_id: int, data: dict, db_path) -> JSONResponse:
    element = elements_db.get_element_by_id(element_id, db_path)
    if element is None:
        return _error("element not found", 404)
    scope = data.get("scope", "element")
    param = data.get("param")
    try:
        result = prefs_db.approve_element(element["key"], param, scope, db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(result)


def _fork_element(element_id: int, data: dict, db_path) -> JSONResponse:
    element = elements_db.get_element_by_id(element_id, db_path)
    if element is None:
        return _error("element not found", 404)
    variant = data.get("variant", "")
    reason = data.get("reason", "")
    try:
        resolved = prefs_db.resolve_all(element["key"], element["role"], db_path)
        resolved_values = {k: v[0] for k, v in resolved.items()}
        result = elements_db.fork_element(element["key"], variant, reason, resolved_values, db_path)
    except (ValueError, AssertionError, sqlite3.IntegrityError) as exc:
        return _error(str(exc))
    return _json_response(result, 201)


def _host_names(db_path=None) -> dict[tuple[str, int], str]:
    """(host_type, host_id) -> name, for every screen, component and flow."""
    return {
        (t, e["id"]): e["name"]
        for t in ("screen", "component", "flow")
        for e in entities_db.list_entities(t, db_path)
    }


def _named_usage(rows: list[dict], names: dict | None = None) -> list[dict]:
    """Usage rows with the host's name added as host_name (None if the host is gone)."""
    names = _host_names() if names is None else names
    return [{**r, "host_name": names.get((r["host_type"], r["host_id"]))} for r in rows]


def _usage_by_element(rows: list[dict]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for r in _named_usage(rows):
        out.setdefault(r["element_id"], []).append(r)
    return out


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
        # Rows written before set_param checked them are left out rather than break every block.
        merged = {n: v for n, v in merged.items() if not elements_db.param_problem(n, str(v))}
        if not merged:
            continue
        declarations = "\n".join(f"  --{name}: {value};" for name, value in sorted(merged.items()))
        blocks.append(f'[data-drift="{_escape_css_selector(element["key"])}"] {{\n{declarations}\n}}')

    css = "\n\n".join(blocks) + ("\n" if blocks else "")
    if use_cache:
        cache["stamp"] = stamp
        cache["css"] = css
    return css

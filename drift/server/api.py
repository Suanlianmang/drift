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
from drift.db import deltas as deltas_db
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import flows as flows_db
from drift.db import notes as notes_db
from drift.db import positions as positions_db
from drift.db import prefs as prefs_db
from drift.db import variants as variants_db

# What a db/ write raises for bad input; handlers turn it into a 400.
_BAD_INPUT = (ValueError, AssertionError, sqlite3.IntegrityError)


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status)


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


def _int_field(data: dict, key: str, required: bool = True) -> int | None:
    value = data.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{key} must be a positive integer")
    return value


# ---------------------------------------------------------------------------
# Screens, components, flows
# ---------------------------------------------------------------------------

async def list_entities(request: Request) -> JSONResponse:
    return JSONResponse(entities_db.list_entities(_kind(request)))


async def set_list_order(request: Request) -> JSONResponse:
    entity_type, ids = _kind(request), (await _body(request)).get("ids")
    if not isinstance(ids, list):
        return _error("ids must be a list")
    try:
        entities_db.set_list_order(entity_type, ids)
    except ValueError as exc:
        return _error(str(exc))
    return JSONResponse({"ok": True})


async def get_entity(request: Request) -> JSONResponse:
    entity_type, entity_id = _kind(request), request.path_params["id"]
    entity = entities_db.get_entity(entity_type, entity_id)
    if entity and entity_type == "flow":
        entity = flow_view.checked(entity)
    return JSONResponse(entity) if entity else _error(f"{entity_type} {entity_id} not found", 404)


async def update_entity(request: Request) -> JSONResponse:
    entity_type, fields = _kind(request), await _body(request)
    fields.pop("force", None)
    conditions = fields.pop("conditions", None)
    unknown = sorted(set(fields) - entities_db.EDITABLE_FIELDS)
    if unknown:
        return _error(f"Unknown field(s): {', '.join(unknown)}")
    if not fields and conditions is None:
        return _error("No fields provided")
    try:
        result = entities_db.update_entity(
            entity_type, request.path_params["id"], log_board=True, conditions=conditions, **fields)
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(result) if result else _error("not found", 404)


async def delete_entity(request: Request) -> JSONResponse:
    deleted = entities_db.delete_entity(_kind(request), request.path_params["id"])
    return JSONResponse({"deleted": True}) if deleted else _error("not found", 404)


async def select_variant(request: Request) -> JSONResponse:
    try:
        entity = variants_db.select_variant(request.path_params["id"], log_board=True)
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(entity) if entity else _error("variant not found", 404)


async def add_verdict(request: Request) -> JSONResponse:
    variant = variants_db.get_variant(request.path_params["id"])
    if variant is None:
        return _error("variant not found", 404)
    data = await _body(request)
    outcome, note = data.get("outcome"), data.get("note")
    if not isinstance(outcome, str) or outcome not in deltas_db.VALID_OUTCOME_TYPES:
        return _error(f"outcome must be one of {', '.join(sorted(deltas_db.VALID_OUTCOME_TYPES))}")
    if note is not None and not isinstance(note, str):
        return _error("note must be a string")
    try:
        delta = deltas_db.add_delta(variant["entity_type"], variant["entity_id"], "verdict",
                                    target=variant.get("label") or variant["file"], reason=(note or "").strip() or None,
                                    variant_id=variant["id"], outcome_type=outcome)
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(delta, 201)


async def list_deltas(request: Request) -> JSONResponse:
    return JSONResponse(deltas_db.list_deltas(_kind(request), request.path_params["id"]))


async def list_notes(request: Request) -> JSONResponse:
    return JSONResponse(notes_db.list_notes(_kind(request), request.path_params["id"]))


async def add_note(request: Request) -> JSONResponse:
    entity_type, data = _kind(request), await _body(request)
    body, kind = data.get("body"), data.get("kind")
    if not isinstance(body, str):
        return _error("body must be a string")
    if kind not in notes_db.NOTE_KINDS:
        return _error(f"kind must be one of {', '.join(notes_db.NOTE_KINDS)}")
    try:
        note = notes_db.add_note(entity_type, request.path_params["id"], body, kind, "user",
                                 variant_id=_int_field(data, "variant_id", required=False))
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(note, 201)


async def resolve_note(request: Request) -> JSONResponse:
    resolved = (await _body(request)).get("resolved")
    if not isinstance(resolved, bool):
        return _error("resolved must be true or false")
    note = notes_db.set_resolved(request.path_params["id"], resolved, "user")
    return JSONResponse(note) if note else _error("note not found", 404)


def _position_rows(data: dict) -> list[tuple[int, float, float]]:
    items = data.get("positions")
    if not isinstance(items, list):
        raise ValueError("positions must be a list")
    rows = []
    for item in items:
        if not isinstance(item, dict) or not {"variant_id", "x", "y"} <= item.keys():
            raise ValueError("each position needs variant_id, x and y")
        rows.append((_int_field(item, "variant_id"), item["x"], item["y"]))
    return rows


async def save_positions(request: Request) -> JSONResponse:
    kind, entity_id = _kind(request, ("screens", "components")), request.path_params["id"]
    try:
        saved = positions_db.save_positions(kind, entity_id, _position_rows(await _body(request)))
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(entities_db.get_entity(kind, entity_id)) if saved else _error("not found", 404)


async def clear_positions(request: Request) -> JSONResponse:
    kind, entity_id = _kind(request, ("screens", "components")), request.path_params["id"]
    if not positions_db.clear_positions(kind, entity_id):
        return _error("not found", 404)
    return JSONResponse(entities_db.get_entity(kind, entity_id))


# ---------------------------------------------------------------------------
# Flow graph
# ---------------------------------------------------------------------------

def _flow_result(flow_id: int, extra: dict | None = None) -> JSONResponse:
    """The flow as GET /api/flows/{id} returns it, after a graph write."""
    entity = entities_db.get_entity("flow", flow_id)
    if entity is None:
        return _error("not found", 404)
    return JSONResponse({**flow_view.checked(entity), **(extra or {})})


async def add_flow_step(request: Request) -> JSONResponse:
    flow_id, data = request.path_params["id"], await _body(request)
    try:
        made = flows_db.add_step(flow_id, _int_field(data, "screen_id"), after=_int_field(data, "after", False))
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return _flow_result(flow_id, {"step_id": made["step_id"]})


async def edit_flow_step(request: Request) -> JSONResponse:
    flow_id, step_id = request.path_params["id"], request.path_params["step"]
    try:
        if request.method == "DELETE":
            flows_db.remove_step(step_id, in_flow=flow_id)
        else:
            position = (await _body(request)).get("position")
            if not isinstance(position, int) or isinstance(position, bool):
                raise ValueError("position must be an integer")
            flows_db.move_step(step_id, position, in_flow=flow_id)
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return _flow_result(flow_id)


# ---------------------------------------------------------------------------
# Elements
# ---------------------------------------------------------------------------

def _named_usage(rows: list[dict]) -> list[dict]:
    """Usage rows with the host's name added as host_name (None if the host is gone)."""
    names = {(t, e["id"]): e["name"] for t in ("screen", "component", "flow") for e in entities_db.list_entities(t)}
    return [{**r, "host_name": names.get((r["host_type"], r["host_id"]))} for r in rows]


def _with_review(element: dict) -> dict:
    """The element plus its preferred-value diff rows and review state."""
    diff = prefs_db.diff_current_vs_preferred(element["id"])
    return {**element, "diff": diff, "state": prefs_db.review_state(diff)}


async def list_elements(_request: Request) -> JSONResponse:
    usage: dict[int, list[dict]] = {}
    for row in _named_usage(elements_db.list_all_usage()):
        usage.setdefault(row["element_id"], []).append(row)
    return JSONResponse([{**_with_review(e), "usage": usage.get(e["id"], [])} for e in elements_db.list_elements()])


async def create_element(request: Request) -> JSONResponse:
    data = await _body(request)
    try:
        element = elements_db.create_element(data.get("role", ""), data.get("variant", ""))
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(element, 201)


async def get_element(request: Request) -> JSONResponse:
    element = elements_db.get_element_by_id(request.path_params["id"])
    return JSONResponse(_with_review(element)) if element else _error("element not found", 404)


async def delete_element(request: Request) -> JSONResponse:
    deleted = elements_db.delete_element(request.path_params["id"])
    return JSONResponse({"deleted": True}) if deleted else _error("not found", 404)


async def patch_element_params(request: Request) -> JSONResponse:
    data = await _body(request)
    if not data:
        return _error("No params provided")
    try:
        result = None
        for name, value in data.items():
            result = elements_db.set_param(request.path_params["id"], name, value, source="set")
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(result)


async def approve_element(request: Request) -> JSONResponse:
    element = elements_db.get_element_by_id(request.path_params["id"])
    if element is None:
        return _error("element not found", 404)
    data = await _body(request)
    try:
        result = prefs_db.approve_element(element["key"], data.get("param"), data.get("scope", "element"))
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(result)


async def fork_element(request: Request) -> JSONResponse:
    element = elements_db.get_element_by_id(request.path_params["id"])
    if element is None:
        return _error("element not found", 404)
    data = await _body(request)
    try:
        resolved = {k: v[0] for k, v in prefs_db.resolve_all(element["key"], element["role"]).items()}
        result = elements_db.fork_element(element["key"], data.get("variant", ""), data.get("reason", ""), resolved)
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(result, 201)


async def element_usage(request: Request) -> JSONResponse:
    return JSONResponse(_named_usage(elements_db.list_usage(request.path_params["id"])))


async def element_history(request: Request) -> JSONResponse:
    return JSONResponse(elements_db.param_history(request.path_params["id"]))


async def unset_element_param(request: Request) -> JSONResponse:
    try:
        removed = elements_db.unset_param(request.path_params["id"], request.path_params["name"])
    except _BAD_INPUT as exc:
        return _error(str(exc), 404)
    return JSONResponse(removed) if removed else _error("no such param", 404)


async def list_prefs(_request: Request) -> JSONResponse:
    return JSONResponse(prefs_db.list_prefs())


async def delete_pref(request: Request) -> JSONResponse:
    data = await _body(request)
    scope, param = data.get("scope", ""), data.get("param", "")
    try:
        if scope not in prefs_db.VALID_SCOPES:
            raise ValueError(f"scope must be one of {', '.join(prefs_db.VALID_SCOPES)}")
        removed = prefs_db.delete_pref(scope, prefs_db.scope_key_for(scope, data.get("key")), param)
    except _BAD_INPUT as exc:
        return _error(str(exc))
    return JSONResponse(removed) if removed else _error("no such preferred value", 404)


# Specific paths before the /api/{kind} ones, which would match them too.
ROUTES = [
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
    Route("/api/variants/{id:int}/verdict", add_verdict, methods=["POST"]),
    Route("/api/notes/{id:int}", resolve_note, methods=["PUT"]),
    Route("/api/flows/{id:int}/steps", add_flow_step, methods=["POST"]),
    Route("/api/flows/{id:int}/steps/{step:int}", edit_flow_step, methods=["PUT", "DELETE"]),
    Route("/api/{kind}/order", set_list_order, methods=["PUT"]),
    Route("/api/{kind}", list_entities, methods=["GET"]),
    Route("/api/{kind}/{id:int}", get_entity, methods=["GET"]),
    Route("/api/{kind}/{id:int}", update_entity, methods=["PUT"]),
    Route("/api/{kind}/{id:int}", delete_entity, methods=["DELETE"]),
    Route("/api/{kind}/{id:int}/positions", save_positions, methods=["PUT"]),
    Route("/api/{kind}/{id:int}/positions", clear_positions, methods=["DELETE"]),
    Route("/api/{kind}/{id:int}/deltas", list_deltas, methods=["GET"]),
    Route("/api/{kind}/{id:int}/notes", list_notes, methods=["GET"]),
    Route("/api/{kind}/{id:int}/notes", add_note, methods=["POST"]),
]


# ---------------------------------------------------------------------------
# elements.css generation
# ---------------------------------------------------------------------------

def _escape_css_selector(value: str) -> str:
    """Escape a value for a CSS attribute-selector string, e.g. [data-drift="VALUE"].

    Defense in depth: db/elements.py's _make_key already restricts role and
    variant to a safe charset.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "").replace("\r", "")


def generate_elements_css() -> str:
    """The aggregate stylesheet: one [data-drift="key"] block per element.

    Each element's declarations are its live params (element_params) merged
    over the resolved role/global preference cascade (param_prefs) — live
    values win on conflict, so approving a value at role/global scope
    propagates to every element that hasn't explicitly overridden it.
    """
    blocks = []
    for element in elements_db.list_elements():
        resolved = prefs_db.resolve_all(element["key"], element["role"])
        merged = {name: value for name, (value, scope) in resolved.items()}
        merged.update(element["params"])
        # Rows written before set_param checked them are left out rather than break every block.
        merged = {n: v for n, v in merged.items() if not elements_db.param_problem(n, str(v))}
        if not merged:
            continue
        declarations = "\n".join(f"  --{name}: {value};" for name, value in sorted(merged.items()))
        blocks.append(f'[data-drift="{_escape_css_selector(element["key"])}"] {{\n{declarations}\n}}')
    return "\n\n".join(blocks) + ("\n" if blocks else "")

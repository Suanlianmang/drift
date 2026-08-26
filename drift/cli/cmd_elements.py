"""cli/cmd_elements.py — `drift elements ...` (P5): identity CRUD, set, approve, fork, usage."""

import argparse

from drift.db import elements as elements_db
from drift.db import prefs as prefs_db


def build_elements_subparser(sub) -> None:
    p = sub.add_parser("elements", help="Element identity commands")
    cmds = p.add_subparsers(dest="command", required=True)

    cmds.add_parser("list", help="List all element identities")

    p_show = cmds.add_parser("show", help="Show one element: current vs preferred params, usage")
    p_show.add_argument("--key", required=True, help='e.g. "button/primary"')

    p_add = cmds.add_parser("add", help="Manually create an element identity")
    p_add.add_argument("--role", required=True)
    p_add.add_argument("--variant", required=True)

    p_del = cmds.add_parser("delete", help="Delete an element identity")
    p_del.add_argument("--id", type=int, required=True)

    p_set = cmds.add_parser("set", help="Set a param's current value")
    p_set.add_argument("--key", required=True)
    p_set.add_argument("--param", required=True)
    p_set.add_argument("--value", required=True)

    p_appr = cmds.add_parser("approve", help="Promote current value(s) into preferred defaults")
    p_appr.add_argument("--key", required=True)
    p_appr.add_argument("--param", default=None, help="Approve one param; omit to approve all current params")
    p_appr.add_argument("--scope", choices=["element", "role", "global"], default="element")

    p_fork = cmds.add_parser("fork", help="Create a new identity forked from an existing one")
    p_fork.add_argument("--from", dest="from_key", required=True)
    p_fork.add_argument("--variant", required=True)
    p_fork.add_argument("--reason", required=True)

    p_usage = cmds.add_parser("usage", help="Where an element identity is referenced")
    p_usage.add_argument("--key", required=True)


def _get_by_key(key: str) -> dict | None:
    return elements_db.get_element_by_key(key)


def dispatch_elements(args: argparse.Namespace) -> dict:
    command = args.command

    if command == "list":
        items = elements_db.list_elements()
        return {"kind": "elements_list", "items": items, "data": items}

    if command == "show":
        element = _get_by_key(args.key)
        if element is None:
            text = f"Error: element {args.key!r} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        diff = prefs_db.diff_current_vs_preferred(element["id"])
        usage = elements_db.list_usage(element["id"])
        data = {"item": element, "diff": diff, "usage": usage}
        return {"kind": "element_detail", **data, "data": data}

    if command == "add":
        try:
            element = elements_db.create_element(args.role, args.variant)
        except ValueError as exc:
            return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}
        text = f"Created element #{element['id']}: {element['key']}"
        return {"kind": "message", "text": text, "data": element}

    if command == "delete":
        deleted = elements_db.delete_element(args.id)
        if not deleted:
            text = f"Error: element #{args.id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"Element #{args.id} deleted.", "data": {"deleted": True}}

    if command == "set":
        element = _get_by_key(args.key)
        if element is None:
            text = f"Error: element {args.key!r} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        result = elements_db.set_param(element["id"], args.param, args.value, source="set")
        text = f"{args.key}: {args.param} = {args.value}"
        return {"kind": "message", "text": text, "data": result}

    if command == "approve":
        try:
            result = prefs_db.approve_element(args.key, args.param, args.scope)
        except ValueError as exc:
            return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}
        param_desc = args.param or "all current params"
        text = f"Approved {param_desc} on {args.key} at scope={args.scope}"
        return {"kind": "message", "text": text, "data": result}

    if command == "fork":
        source = _get_by_key(args.from_key)
        if source is None:
            text = f"Error: element {args.from_key!r} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        resolved = prefs_db.resolve_all(source["key"], source["role"])
        resolved_values = {k: v[0] for k, v in resolved.items()}
        try:
            result = elements_db.fork_element(args.from_key, args.variant, args.reason, resolved_values)
        except ValueError as exc:
            return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}
        text = f"Forked {result['key']} from {args.from_key} — {args.reason}"
        return {"kind": "message", "text": text, "data": result}

    if command == "usage":
        element = _get_by_key(args.key)
        if element is None:
            text = f"Error: element {args.key!r} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        usage = elements_db.list_usage(element["id"])
        lines = [f"=== USAGE: {args.key} ==="]
        for u in usage:
            lines.append(f"  {u['host_type']} #{u['host_id']}  {u['file']}")
        if not usage:
            lines.append("  (none)")
        return {"kind": "lines", "lines": lines, "data": usage}

    text = f"Error: Unknown elements command: {command!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}

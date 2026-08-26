"""cli/cmd_checklist.py — `drift checklist show|set` (P10 checklist gate)."""

import argparse

from drift.db import quality as quality_db

_ENTITY_TYPES = ("screen", "component", "flow")


def build_checklist_subparser(sub) -> None:
    p = sub.add_parser("checklist", help="Per-entity edge-case checklist (empty/overflow/error/loading)")
    cmds = p.add_subparsers(dest="command", required=True)

    p_show = cmds.add_parser("show", help="Show checklist for an entity, seeding defaults if absent")
    p_show.add_argument("--type", required=True, choices=_ENTITY_TYPES)
    p_show.add_argument("--id", type=int, required=True)

    p_set = cmds.add_parser("set", help="Set the status of one checklist item")
    p_set.add_argument("--type", required=True, choices=_ENTITY_TYPES)
    p_set.add_argument("--id", type=int, required=True)
    p_set.add_argument("--item", required=True)
    p_set.add_argument("--status", required=True, choices=["pending", "done", "na"])


def dispatch_checklist(args: argparse.Namespace) -> dict:
    if args.command == "show":
        items = quality_db.ensure_checklist(args.type, args.id)
        return {"kind": "checklist", "entity_type": args.type, "entity_id": args.id, "items": items, "data": items}

    if args.command == "set":
        item = quality_db.set_checklist_item(args.type, args.id, args.item, args.status)
        if item is None:
            text = f"Error: checklist item {args.item!r} not found on {args.type} #{args.id} — run 'checklist show' first."
            return {"kind": "error", "text": text, "data": {"error": text}}
        text = f"{args.type} #{args.id} checklist: {args.item} → {args.status}"
        return {"kind": "message", "text": text, "data": item}

    text = f"Error: Unknown checklist command: {args.command!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}

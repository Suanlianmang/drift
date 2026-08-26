"""
cli/cmd_entities.py — screens / components / flows subcommands.

Generic over entity_type: the three entity types share an identical command
surface (list/add/show/set-status/...), plus a couple of type-specific
commands (set-parent on screens; link/unlink on components and flows).
"""

import argparse

from drift.db import entities as entities_db
from drift.db import variants as variants_db
from drift.db import deltas as deltas_db

_STATUS_CHOICES = ["exploring", "approved", "finalised"]
_DELTA_TYPE_CHOICES = ["layout", "copy", "color", "spacing", "interaction", "other"]


def _resolve_id_or_name(entity_type: str, value: str) -> int:
    try:
        return int(value)
    except ValueError:
        pass
    item = entities_db.get_entity_by_name(entity_type, value)
    if item is None:
        raise ValueError(f"{entity_type.capitalize()} {value!r} not found")
    return item["id"]


def _not_found(entity_type: str, entity_id) -> dict:
    text = f"Error: {entity_type.capitalize()} {entity_id} not found."
    return {"kind": "error", "text": text, "data": {"error": text}}


def build_entity_subparser(sub, group_name: str, entity_type: str) -> None:
    p_group = sub.add_parser(group_name, help=f"{entity_type.capitalize()} commands")
    cmds = p_group.add_subparsers(dest="command", required=True)

    cmds.add_parser("list", help=f"List all {group_name}")

    p = cmds.add_parser("add", help=f"Create a new {entity_type}")
    p.add_argument("--name", required=True)
    p.add_argument("--description")
    p.add_argument("--usage")
    p.add_argument("--file", help="First variant file (optional)")
    if entity_type == "component":
        p.add_argument("--force", action="store_true", help="Skip late-extraction guard")

    p = cmds.add_parser("show", help=f"Show full {entity_type} detail")
    p.add_argument("--id", type=int, required=True)

    p = cmds.add_parser("set-status", help="Update status")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--status", required=True, choices=_STATUS_CHOICES)
    p.add_argument("--force", action="store_true", help="Skip the checklist gate on finalised")

    p = cmds.add_parser("set-rationale", help="Set rationale")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--rationale", required=True)

    p = cmds.add_parser("set-description", help="Update description")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--description", required=True)

    p = cmds.add_parser("rename", help="Rename")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--name", required=True)

    p = cmds.add_parser("delete", help="Delete and cascade variants")
    p.add_argument("--id", type=int, required=True)

    p = cmds.add_parser("set-hypothesis", help="Set working hypothesis")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--hypothesis", required=True)

    p = cmds.add_parser("set-focus", help="Set attention focus area")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--area", required=True)

    cmds.add_parser("needs-review", help="Mark for human review").add_argument("--id", type=int, required=True)
    cmds.add_parser("clear-needs-review", help="Clear review flag").add_argument("--id", type=int, required=True)

    p = cmds.add_parser("record-outcome", help="Record outcome on a delta")
    p.add_argument("--delta-id", type=int, required=True, dest="delta_id")
    p.add_argument("--outcome", required=True)

    p = cmds.add_parser("select-variant", help="Set variant as selected")
    p.add_argument("--variant-id", type=int, default=None, dest="variant_id")
    p.add_argument("--id", type=int, default=None)
    p.add_argument("--file", default=None)
    p.add_argument("--rationale", default=None, help="Override the rationale carried onto the parent")

    p = cmds.add_parser("set-variant-rationale", help="Set rationale on a variant")
    p.add_argument("--variant-id", type=int, required=True, dest="variant_id")
    p.add_argument("--rationale", required=True)

    p = cmds.add_parser("flag-variant", help="Flag a variant as needs-revision")
    p.add_argument("--variant-id", type=int, required=True, dest="variant_id")
    p.add_argument("--reason", default=None)

    cmds.add_parser("unflag-variant", help="Clear flag on a variant").add_argument(
        "--variant-id", type=int, required=True, dest="variant_id"
    )

    p = cmds.add_parser("remove-variant", help="Delete a variant")
    p.add_argument("--variant-id", type=int, required=True, dest="variant_id")

    p = cmds.add_parser("move-variant", help="Move a variant to a different parent")
    p.add_argument("--variant-id", type=int, required=True, dest="variant_id")
    p.add_argument("--to", type=int, required=True, dest="to_id")

    p = cmds.add_parser("change", help="Record a design change delta")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--type", required=True, choices=_DELTA_TYPE_CHOICES)
    p.add_argument("--target", required=True)
    p.add_argument("--from", dest="from_val", default=None)
    p.add_argument("--to", dest="to_val", default=None)
    p.add_argument("--reason", default=None)

    if entity_type == "screen":
        p = cmds.add_parser("set-parent", help="Set or clear screen parent")
        p.add_argument("--id", type=int, required=True)
        p.add_argument("--parent", type=int, default=None)

    if entity_type in {"component", "flow"}:
        p = cmds.add_parser("link", help=f"Link {entity_type} to a screen")
        p.add_argument("--id", required=True)
        p.add_argument("--screen", required=True)

        p = cmds.add_parser("unlink", help=f"Unlink {entity_type} from a screen")
        p.add_argument("--id", required=True)
        p.add_argument("--screen", required=True)


def dispatch_entity(entity_type: str, args: argparse.Namespace) -> dict:
    command = args.command

    if command == "list":
        items = entities_db.list_entities(entity_type)
        return {"kind": "entity_list", "entity_type": entity_type, "items": items, "data": items}

    if command == "add":
        if entity_type == "component" and not getattr(args, "force", False):
            screens = entities_db.list_entities("screen")
            finalized = [s for s in screens if s["status"] in ("approved", "finalised")]
            if len(finalized) < 2:
                text = ("Warning: fewer than 2 approved/finalised screens exist. Components should be "
                        "extracted only when the same UI is confirmed in 2+ screens. Use --force to register anyway.")
                return {"kind": "error", "text": text, "data": {"error": text}}
        item = entities_db.create_entity(entity_type, args.name, getattr(args, "description", None), getattr(args, "usage", None))
        lines = [f"Created {entity_type} #{item['id']}: {item['name']}"]
        first_file = getattr(args, "file", None)
        if first_file:
            variant = variants_db.create_variant(entity_type, item["id"], first_file, label="v1")
            item = variants_db.select_variant(entity_type, variant["id"])
            lines.append(f"  Added variant #{variant['id']}: {first_file}")
            lines.append(f"  Selected: {first_file}")
        return {"kind": "lines", "lines": lines, "data": item}

    if command == "show":
        item = entities_db.get_entity(entity_type, args.id)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "entity_detail", "entity_type": entity_type, "item": item, "data": item}

    if command == "set-status":
        if args.status == "finalised" and not getattr(args, "force", False):
            from drift.db import quality as quality_db
            all_done, pending = quality_db.checklist_complete(entity_type, args.id)
            if not all_done:
                text = (f"Error: {entity_type} #{args.id} has pending checklist items: {', '.join(pending)}. "
                        f"Use --force to finalise anyway.")
                return {"kind": "error", "text": text, "data": {"error": text, "pending": pending}}
        item = entities_db.update_entity(entity_type, args.id, status=args.status)
        if item is None:
            return _not_found(entity_type, args.id)
        text = f"{entity_type.capitalize()} #{item['id']} status → {item['status']}"
        if args.status == "finalised" and getattr(args, "force", False):
            text += "  (checklist gate skipped via --force)"
        return {"kind": "message", "text": text, "data": item}

    if command == "set-rationale":
        item = entities_db.update_entity(entity_type, args.id, rationale=args.rationale)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{item['id']} rationale updated.", "data": item}

    if command == "set-description":
        item = entities_db.update_entity(entity_type, args.id, description=args.description)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{item['id']} description updated.", "data": item}

    if command == "rename":
        item = entities_db.update_entity(entity_type, args.id, name=args.name)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{item['id']} renamed to: {item['name']}", "data": item}

    if command == "delete":
        deleted = entities_db.delete_entity(entity_type, args.id)
        if not deleted:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{args.id} deleted.", "data": {"deleted": True}}

    if command == "set-hypothesis":
        item = entities_db.update_entity(entity_type, args.id, hypothesis=args.hypothesis)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{args.id} hypothesis updated.", "data": item}

    if command == "set-focus":
        item = entities_db.update_entity(entity_type, args.id, focus=args.area)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{args.id} focus updated.", "data": item}

    if command == "needs-review":
        item = entities_db.update_entity(entity_type, args.id, needs_review=1)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{args.id} marked for review.", "data": item}

    if command == "clear-needs-review":
        item = entities_db.update_entity(entity_type, args.id, needs_review=0)
        if item is None:
            return _not_found(entity_type, args.id)
        return {"kind": "message", "text": f"{entity_type.capitalize()} #{args.id} review cleared.", "data": item}

    if command == "record-outcome":
        delta = deltas_db.update_delta_outcome(args.delta_id, args.outcome)
        if delta is None:
            text = f"Error: Delta {args.delta_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"Delta #{args.delta_id} outcome recorded.", "data": delta}

    if command == "select-variant":
        variant_id = args.variant_id
        if variant_id is None:
            if args.id is None or args.file is None:
                text = "Error: Provide --variant-id or both --id and --file."
                return {"kind": "error", "text": text, "data": {"error": text}}
            entity = entities_db.get_entity(entity_type, args.id)
            if entity is None:
                return _not_found(entity_type, args.id)
            match = next((v for v in entity["variants"] if v["file"] == args.file), None)
            if match is None:
                text = f"Error: No variant with file '{args.file}' on {entity_type} #{args.id}."
                return {"kind": "error", "text": text, "data": {"error": text}}
            variant_id = match["id"]
        item = variants_db.select_variant(entity_type, variant_id)
        if item is None:
            text = f"Error: {entity_type.capitalize()} variant {variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}

        # Carry the variant's rationale onto the parent when the parent has
        # none yet; --rationale always overrides; never clobber a non-empty
        # parent rationale silently.
        override_rationale = getattr(args, "rationale", None)
        selected_variant = next((v for v in item["variants"] if v["id"] == variant_id), None)
        if override_rationale:
            item = entities_db.update_entity(entity_type, item["id"], rationale=override_rationale)
        elif not item.get("rationale") and selected_variant and selected_variant.get("rationale"):
            item = entities_db.update_entity(entity_type, item["id"], rationale=selected_variant["rationale"])

        text = f"Selected variant {variant_id} on {entity_type} #{item['id']}: {item['selected_file']}"
        return {"kind": "message", "text": text, "data": item}

    if command == "set-variant-rationale":
        v = variants_db.update_variant(entity_type, args.variant_id, rationale=args.rationale)
        if v is None:
            text = f"Error: {entity_type.capitalize()} variant {args.variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"{entity_type.capitalize()} variant #{v['id']} rationale updated.", "data": v}

    if command == "flag-variant":
        v = variants_db.update_variant(entity_type, args.variant_id, flag="needs-revision", flag_reason=getattr(args, "reason", None))
        if v is None:
            text = f"Error: {entity_type.capitalize()} variant {args.variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"{entity_type.capitalize()} variant #{v['id']} flagged: needs-revision", "data": v}

    if command == "unflag-variant":
        v = variants_db.update_variant(entity_type, args.variant_id, flag=None, flag_reason=None)
        if v is None:
            text = f"Error: {entity_type.capitalize()} variant {args.variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"{entity_type.capitalize()} variant #{v['id']} unflagged.", "data": v}

    if command == "remove-variant":
        deleted = variants_db.delete_variant(entity_type, args.variant_id)
        if not deleted:
            text = f"Error: {entity_type.capitalize()} variant {args.variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"{entity_type.capitalize()} variant #{args.variant_id} removed.", "data": {"deleted": True}}

    if command == "move-variant":
        v = variants_db.move_variant(entity_type, args.variant_id, args.to_id)
        if v is None:
            text = f"Error: {entity_type.capitalize()} variant {args.variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"{entity_type.capitalize()} variant #{v['id']} moved to #{args.to_id}.", "data": v}

    if command == "change":
        prior = deltas_db.list_deltas(entity_type, args.id)
        matching = [d for d in prior if d.get("target") == args.target]
        warn = ""
        if matching:
            warn = f"Warning: target \"{args.target}\" was changed {len(matching)} time(s) before — check for regressions.\n"
        delta = deltas_db.add_delta(
            entity_type=entity_type, entity_id=args.id, type=args.type, target=args.target,
            from_val=getattr(args, "from_val", None), to_val=getattr(args, "to_val", None),
            reason=getattr(args, "reason", None),
        )
        text = f"{warn}Recorded change on {entity_type} #{args.id}: {args.type} on \"{args.target}\" (delta #{delta['id']})"
        return {"kind": "message", "text": text, "data": delta}

    if command == "set-parent":
        item = entities_db.set_screen_parent(args.id, args.parent)
        if item is None:
            return _not_found(entity_type, args.id)
        text = f"Screen #{item['id']} parent cleared." if args.parent is None else f"Screen #{item['id']} parent → #{args.parent}"
        return {"kind": "message", "text": text, "data": item}

    if command == "link":
        entity_id = _resolve_id_or_name(entity_type, args.id)
        screen_id = _resolve_id_or_name("screen", args.screen)
        if entity_type == "component":
            entities_db.link_component_screen(entity_id, screen_id)
        else:
            entities_db.link_flow_screen(entity_id, screen_id)
        text = f"Linked {entity_type} #{entity_id} to screen #{screen_id}."
        return {"kind": "message", "text": text, "data": {"linked": True}}

    if command == "unlink":
        entity_id = _resolve_id_or_name(entity_type, args.id)
        screen_id = _resolve_id_or_name("screen", args.screen)
        removed = (entities_db.unlink_component_screen if entity_type == "component" else entities_db.unlink_flow_screen)(entity_id, screen_id)
        if not removed:
            text = f"Error: Link between {entity_type} #{entity_id} and screen #{screen_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "message", "text": f"Unlinked {entity_type} #{entity_id} from screen #{screen_id}.", "data": {"deleted": True}}

    text = f"Error: Unknown {entity_type} command: {command!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}

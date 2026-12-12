"""cli/cmd_screen_types.py — `drift screen-type ...`: named viewport sizes for screen variants."""

import argparse

from drift.analysis.screen_types import parse_size
from drift.db import screen_types as screen_types_db


def build_screen_types_subparser(sub) -> None:
    p = sub.add_parser("screen-type", help="Screen type (viewport size) commands")
    cmds = p.add_subparsers(dest="command", required=True)

    p_add = cmds.add_parser("add", help="Add a screen type")
    p_add.add_argument("name")
    p_add.add_argument("size", help="<W>x<H>, e.g. 375x667")

    cmds.add_parser("list", help="List screen types")

    p_edit = cmds.add_parser("edit", help="Rename or resize a screen type")
    p_edit.add_argument("name")
    p_edit.add_argument("--name", dest="new_name", default=None)
    p_edit.add_argument("--size", default=None, help="<W>x<H>")

    p_rm = cmds.add_parser("rm", help="Remove a screen type with no variants")
    p_rm.add_argument("name")


def _error(text: str, **extra) -> dict:
    text = f"Error: {text}"
    return {"kind": "error", "text": text, "data": {"error": text, **extra}}


def _size(t: dict) -> str:
    return f"{t['width']}x{t['height']}"


def _count(n: int) -> str:
    return f"{n} variant" if n == 1 else f"{n} variants"


def dispatch_screen_types(args: argparse.Namespace) -> dict:
    try:
        return _dispatch(args)
    except ValueError as exc:
        return _error(str(exc))


def _dispatch(args: argparse.Namespace) -> dict:
    if args.command == "add":
        width, height = parse_size(args.size)
        t = screen_types_db.add(args.name, width, height)
        return {"kind": "message", "text": f"Added screen type {t['name']} {_size(t)}.", "data": t}

    if args.command == "list":
        types = screen_types_db.list_types()
        lines = [f"{t['name']} {_size(t)} ({_count(t['variants'])})" for t in types]
        return {"kind": "lines", "lines": lines, "data": types}

    if args.command == "edit":
        if args.new_name is None and args.size is None:
            return _error("give --name or --size.")
        size = parse_size(args.size) if args.size is not None else None
        t = screen_types_db.edit(args.name, new_name=args.new_name, size=size)
        return {"kind": "message", "text": f"Updated screen type {t['name']} {_size(t)}.", "data": t}

    if args.command == "rm":
        res = screen_types_db.remove(args.name)
        if res.get("last"):
            return _error(f"screen type {args.name} is the only one; a project keeps at least one.", variants=0)
        if not res["removed"]:
            n = res["variants"]
            return _error(
                f"screen type {args.name} has {n} variants; move them with 'drift screens set-variant-type' first.",
                variants=n,
            )
        return {"kind": "message", "text": f"Removed screen type {args.name}.",
                "data": {"removed": True, "name": args.name}}

    return _error(f"Unknown screen-type command: {args.command!r}")

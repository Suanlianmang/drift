"""cli/cmd_screen_types.py — `drift screen-type ...`: named viewport sizes for screen variants."""

import typer

from drift.analysis.screen_types import parse_size
from drift.cli.common import command, error, group, lines, message
from drift.db import screen_types as screen_types_db

app = group("screen-type", "Screen type (viewport size) commands")


def _size(t: dict) -> str:
    return f"{t['width']}x{t['height']}"


def _count(n: int) -> str:
    return f"{n} variant" if n == 1 else f"{n} variants"


@command(app, "add", help="Add a screen type")
def add(name: str, size: str = typer.Argument(..., help="<W>x<H>, e.g. 375x667")) -> dict:
    width, height = parse_size(size)
    t = screen_types_db.add(name, width, height)
    return message(f"Added screen type {t['name']} {_size(t)}.", t)


@command(app, "list", help="List screen types")
def list_() -> dict:
    types = screen_types_db.list_types()
    return lines([f"{t['name']} {_size(t)} ({_count(t['variants'])})" for t in types], types)


@command(app, "edit", help="Rename or resize a screen type")
def edit(name: str, new_name: str | None = typer.Option(None, "--name"),
         size: str | None = typer.Option(None, "--size", help="<W>x<H>")) -> dict:
    if new_name is None and size is None:
        return error("give --name or --size.")
    t = screen_types_db.edit(name, new_name=new_name, size=parse_size(size) if size is not None else None)
    return message(f"Updated screen type {t['name']} {_size(t)}.", t)


@command(app, "rm", help="Remove a screen type with no variants")
def rm(name: str) -> dict:
    res = screen_types_db.remove(name)
    if res.get("last"):
        return error(f"screen type {name} is the only one; a project keeps at least one.", variants=0)
    if not res["removed"]:
        n = res["variants"]
        return error(f"screen type {name} has {n} variants; move them with 'drift screens set-variant-type' first.",
                     variants=n)
    return message(f"Removed screen type {name}.", {"removed": True, "name": name})

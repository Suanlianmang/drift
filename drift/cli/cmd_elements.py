"""cli/cmd_elements.py — `drift elements ...` (P5): identity CRUD, set, approve, fork."""

from typing import Literal

import typer

from drift.cli.common import command, error, group, lines, message
from drift.db import elements as elements_db
from drift.db import prefs as prefs_db


app = group("elements", "Element identity commands")

Scope = Literal["element", "role", "global"]


def _not_found(key: str) -> dict:
    return error(f"element {key!r} not found.")


@command(app, "show", help="Show one element: current vs preferred params, usage")
def show(key: str = typer.Option(..., "--key", help='e.g. "button/primary"')) -> dict:
    element = elements_db.get_element_by_key(key)
    if element is None:
        return _not_found(key)
    data = {"item": element, "diff": prefs_db.diff_current_vs_preferred(element["id"]),
            "usage": elements_db.list_usage(element["id"])}
    return {"kind": "element_detail", **data, "data": data}


@command(app, "add", help="Manually create an element identity")
def add(role: str = typer.Option(..., "--role"), variant: str = typer.Option(..., "--variant")) -> dict:
    element = elements_db.create_element(role, variant)
    return message(f"Created element #{element['id']}: {element['key']}", element)


@command(app, "delete", help="Delete an element identity")
def delete(id: int = typer.Option(..., "--id")) -> dict:
    if not elements_db.delete_element(id):
        return error(f"element #{id} not found.")
    return message(f"Element #{id} deleted.", {"deleted": True})


@command(app, "set", help="Set a param's current value")
def set_(key: str = typer.Option(..., "--key"), param: str = typer.Option(..., "--param"),
         value: str = typer.Option(..., "--value")) -> dict:
    element = elements_db.get_element_by_key(key)
    if element is None:
        return _not_found(key)
    result = elements_db.set_param(element["id"], param, value, source="set")
    return message(f"{key}: {param} = {value}", result)


@command(app, "unset", help="Remove a param's current value from an element")
def unset(key: str = typer.Option(..., "--key"), param: str = typer.Option(..., "--param")) -> dict:
    element = elements_db.get_element_by_key(key)
    if element is None:
        return _not_found(key)

    removed = elements_db.unset_param(element["id"], param)
    if removed is None:
        current = ", ".join(sorted(element["params"])) or "(none)"
        return error(f"{key} has no param {param!r} (current: {current}).")

    out = [f"{key}: {param} unset (was {removed['value']})"]
    notes = []
    pref = prefs_db.resolve_all(element["key"], element["role"]).get(param)
    if pref is not None:
        value, scope = pref
        key_part = f" --key {key}" if scope != "global" else ""
        notes.append(f"still resolves to {value} via {scope} pref — "
                     f"`drift elements unapprove --param {param} --scope {scope}{key_part}`")
    out += [f"  note: {note}" for note in notes]
    return lines(out, {"key": key, "param": param, "removed": removed, "notes": notes})


@command(app, "approve", help="Promote current value(s) into preferred defaults")
def approve(key: str = typer.Option(..., "--key"),
            param: str | None = typer.Option(None, "--param", help="Approve one param; omit to approve all current params"),
            scope: Scope = typer.Option("element", "--scope")) -> dict:
    result = prefs_db.approve_element(key, param, scope)
    return message(f"Approved {param or 'all current params'} on {key} at scope={scope}", result)


@command(app, "unapprove", help="Remove a preferred default (undo approve). --key required for element/role scope")
def unapprove(param: str = typer.Option(..., "--param"),
              scope: Scope = typer.Option(..., "--scope"),
              key: str | None = typer.Option(None, "--key", help="Required for --scope element or --scope role")) -> dict:
    if scope != "global" and not key:
        return error(f"--scope {scope} requires --key.")
    if scope == "global" and key:
        return error("--scope global does not take --key.")
    scope_key = prefs_db.scope_key_for(scope, key)
    removed = prefs_db.delete_pref(scope, scope_key, param)
    if removed is None:
        suffix = f" on {scope_key}" if scope != "global" else ""
        return error(f"no {scope} pref for {param!r}{suffix}.")
    return message(f"Unapproved {param} at scope={scope} ({scope_key}) (was {removed['value']})", removed)


@command(app, "fork", help="Create a new identity forked from an existing one")
def fork(from_key: str = typer.Option(..., "--from"), variant: str = typer.Option(..., "--variant"),
         reason: str = typer.Option(..., "--reason")) -> dict:
    source = elements_db.get_element_by_key(from_key)
    if source is None:
        return _not_found(from_key)
    resolved = {k: v[0] for k, v in prefs_db.resolve_all(source["key"], source["role"]).items()}
    result = elements_db.fork_element(from_key, variant, reason, resolved)
    return message(f"Forked {result['key']} from {from_key} — {reason}", result)

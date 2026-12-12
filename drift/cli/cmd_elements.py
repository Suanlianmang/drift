"""cli/cmd_elements.py — `drift elements ...` (P5): identity CRUD, set, approve, fork, usage."""

from typing import Literal

import typer

from drift import paths
from drift.analysis import var_scope
from drift.analysis.scan import scan_html
from drift.analysis.var_scope import ParamsByKey, ScopeReport, Target, VarScope
from drift.cli import cmd_quality
from drift.cli.common import command, error, group, lines, message
from drift.db import elements as elements_db
from drift.db import prefs as prefs_db

_CANDIDATE_CAP = 6
_NO_TARGET_REASON = {
    "no-match": "matches nothing on the page (JS-added class?)",
    "unsupported": "not checked (nested rule, invalid selector, or browser unavailable)",
}


app = group("elements", "Element identity commands")

Scope = Literal["element", "role", "global"]


def _not_found(key: str) -> dict:
    return error(f"element {key!r} not found.")


@command(app, "list", help="List all element identities")
def list_() -> dict:
    items = elements_db.list_elements()
    return {"kind": "elements_list", "items": items, "data": items}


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
    if removed["source"] == "scan":
        notes.append(f'came from an inline style="--{param}:…" in a design file '
                     "— the next scan re-adds it; remove it there.")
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


@command(app, "usage", help="Where an element identity is referenced")
def usage(key: str = typer.Option(..., "--key")) -> dict:
    element = elements_db.get_element_by_key(key)
    if element is None:
        return _not_found(key)
    rows = elements_db.list_usage(element["id"])
    out = [f"=== USAGE: {key} ==="] + [f"  {u['host_type']} #{u['host_id']}  {u['file']}" for u in rows]
    return lines(out if rows else out + ["  (none)"], rows)


def _read_design_file(name: str) -> str | None:
    """None if missing/unreadable — same "not found or unreadable" gate cmd_quality.lint_file uses."""
    try:
        return (paths.DESIGN_DIR / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _ordered_key_union(report: ScopeReport, scan_keys: list[str]) -> list[str]:
    """report.keys unioned with the scanner's own keys, deterministic source
    order (never a bare set — set iteration order isn't stable across runs,
    and this order feeds directly into "defined on: ..." output)."""
    keys = list(report.keys)
    seen = set(keys)
    for key in scan_keys:
        if key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def _defined_on(bare_name: str, params_by_key: ParamsByKey) -> tuple[str, ...]:
    """Every key in this file (not just a given var's own governing chain)
    whose params define `bare_name` — surfaced so an UNRESOLVED var() can
    point at a sibling element that already has the value."""
    return tuple(key for key, entry in params_by_key.items() if bare_name in entry)


def _format_capped(keys: tuple[str, ...] | list[str], limit: int = _CANDIDATE_CAP) -> str:
    text = ", ".join(keys[:limit])
    return text + ", …" if len(keys) > limit else text


def _rhs_no_targets(use: VarScope, report: ScopeReport) -> str:
    reason = _NO_TARGET_REASON[use.match]
    if not report.keys:
        return f"? {reason} — this file has no data-drift element"
    return f"? {reason} — file keys: {_format_capped(report.keys)}"


def _rhs_tail(target: Target, bare_name: str, params_by_key: ParamsByKey, defined_on: tuple[str, ...], *, with_chain: bool) -> str:
    """The "= ..." part (or, for an untagged/unknown-ancestry target, the
    whole UNRESOLVED phrase) for one target. `with_chain` includes the
    "(chain ...)" detail — used for the single-target line, since a
    multi-target sub-line already shows the chain in its own "[...]" bracket.
    """
    if not target.chain:
        return f"UNRESOLVED — tag {target.element} or an ancestor"

    resolution = var_scope.resolve(target, bare_name, params_by_key)
    if resolution is not None:
        inherited = ", inherited" if resolution.inherited else ""
        return f"{resolution.value} ({resolution.source} @ {resolution.key}{inherited})"
    defined_str = ", ".join(defined_on) if defined_on else "—"
    if with_chain:
        chain_str = " › ".join(target.chain)
        return f"UNRESOLVED (chain {chain_str}; defined on: {defined_str})"
    return f"UNRESOLVED (defined on: {defined_str})"


def _rhs_single_target(target: Target, bare_name: str, params_by_key: ParamsByKey, defined_on: tuple[str, ...]) -> str:
    if not target.chain:
        return "(no data-drift ancestor) " + _rhs_tail(target, bare_name, params_by_key, defined_on, with_chain=True)

    label = target.chain[0] + (f" ×{target.count}" if target.count > 1 else "")
    return f"{label} = {_rhs_tail(target, bare_name, params_by_key, defined_on, with_chain=True)}"


def _format_resolve_use(use: VarScope, params_by_key: ParamsByKey, report: ScopeReport) -> list[str]:
    bare_name = use.name[2:]
    selector = use.selector if use.selector is not None else "inline style"
    header = f"  L{use.line}  var({use.name})  {selector} → "

    if not use.targets:
        return [header + _rhs_no_targets(use, report)]

    defined_on = _defined_on(bare_name, params_by_key)
    if len(use.targets) == 1:
        return [header + _rhs_single_target(use.targets[0], bare_name, params_by_key, defined_on)]

    lines = [f"{header}{len(use.targets)} targets"]
    for target in use.targets:
        chain_str = " › ".join(target.chain)
        tail = _rhs_tail(target, bare_name, params_by_key, defined_on, with_chain=False)
        lines.append(f"      {target.element} [{chain_str}] = {tail}")
    return lines


def _use_to_json(use: VarScope, params_by_key: ParamsByKey, report: ScopeReport, status: str) -> dict:
    bare_name = use.name[2:]
    targets_json = []
    for target in use.targets:
        resolution = var_scope.resolve(target, bare_name, params_by_key) if target.chain else None
        resolved_json = None
        if resolution is not None:
            resolved_json = {
                "key": resolution.key, "value": resolution.value,
                "source": resolution.source, "inherited": resolution.inherited,
            }
        targets_json.append({
            "element": target.element, "count": target.count,
            "chain": list(target.chain), "resolved": resolved_json,
        })

    show_candidates = use.match in ("no-match", "unsupported") or not var_scope.governing_keys(use.targets)
    return {
        "line": use.line, "var": use.name, "fallback": use.fallback, "context": use.context,
        "selector": use.selector, "match": use.match, "status": status,
        "defined_on": list(_defined_on(bare_name, params_by_key)),
        "targets": targets_json,
        "candidates": list(report.keys) if show_candidates else [],
    }


@command(app, "resolve", help="For each var() in a design file: governing data-drift key(s) and what it resolves to")
def resolve(
    file_name: str = typer.Option(..., "--file", help="File name in .drift/design/"),
    line: int | None = typer.Option(None, "--line", help="Only var() uses on this line"),
    var: str | None = typer.Option(None, "--var", help='Only this param, e.g. "radius" or "--radius"'),
    unresolved: bool = typer.Option(False, "--unresolved", help="Only uses whose status isn't fully resolved"),
) -> dict:
    text = _read_design_file(file_name)
    if text is None:
        error_text = f"Error: not found or unreadable in .drift/design/: {file_name}"
        return {"kind": "error", "text": error_text, "data": {"error": error_text}}

    report = var_scope.analyze(text, (paths.DESIGN_DIR / file_name).resolve().as_uri())
    scan_keys = [element.key for element in scan_html(text).elements]
    params_by_key = cmd_quality.params_by_key(_ordered_key_union(report, scan_keys))

    uses = list(report.uses)
    if line is not None:
        uses = [use for use in uses if use.line == line]
    if var:
        wanted_name = var[2:] if var.startswith("--") else var
        uses = [use for use in uses if use.name[2:] == wanted_name]

    # VarScope/Target are NamedTuples of only hashable fields, so `use` itself
    # is a safe, collision-free dict key here (no need for id()).
    statuses = {use: var_scope.use_status(use, params_by_key) for use in uses}
    if unresolved:
        uses = [use for use in uses if statuses[use] != "resolved"]

    counts = {"total": len(uses), "resolved": 0, "unresolved": 0, "partial": 0, "unknown": 0}
    for use in uses:
        counts[statuses[use]] += 1

    lines = [
        f"=== RESOLVE {file_name}: {counts['total']} var() use(s) — {counts['resolved']} resolved, "
        f"{counts['unresolved']} unresolved, {counts['partial']} partial, {counts['unknown']} unknown ==="
    ]
    uses_json = []
    for use in uses:
        lines.extend(_format_resolve_use(use, params_by_key, report))
        uses_json.append(_use_to_json(use, params_by_key, report, statuses[use]))
    if not uses:
        lines.append("  (none)")

    data = {"file": file_name, "summary": counts, "uses": uses_json}
    return {"kind": "lines", "lines": lines, "data": data}

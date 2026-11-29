"""cli/cmd_elements.py — `drift elements ...` (P5): identity CRUD, set, approve, fork, usage."""

import argparse

from drift import paths
from drift.analysis import var_scope
from drift.analysis.scan import scan_html
from drift.analysis.var_scope import ParamsByKey, ScopeReport, Target, VarScope
from drift.cli import cmd_quality
from drift.db import elements as elements_db
from drift.db import prefs as prefs_db

_CANDIDATE_CAP = 6
_NO_TARGET_REASON = {
    "no-match": "no markup match (script-built / JS-added class)",
    "unsupported": "selector unsupported (script-built markup or unsupported selector grammar)",
}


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

    p_unset = cmds.add_parser("unset", help="Remove a param's current value from an element")
    p_unset.add_argument("--key", required=True)
    p_unset.add_argument("--param", required=True)

    p_appr = cmds.add_parser("approve", help="Promote current value(s) into preferred defaults")
    p_appr.add_argument("--key", required=True)
    p_appr.add_argument("--param", default=None, help="Approve one param; omit to approve all current params")
    p_appr.add_argument("--scope", choices=["element", "role", "global"], default="element")

    p_unappr = cmds.add_parser("unapprove", help="Remove a preferred default (undo approve). --key required for element/role scope")
    p_unappr.add_argument("--param", required=True)
    p_unappr.add_argument("--scope", choices=["element", "role", "global"], required=True)
    p_unappr.add_argument("--key", default=None, help="Required for --scope element or --scope role")

    p_fork = cmds.add_parser("fork", help="Create a new identity forked from an existing one")
    p_fork.add_argument("--from", dest="from_key", required=True)
    p_fork.add_argument("--variant", required=True)
    p_fork.add_argument("--reason", required=True)

    p_usage = cmds.add_parser("usage", help="Where an element identity is referenced")
    p_usage.add_argument("--key", required=True)

    p_resolve = cmds.add_parser("resolve", help="For each var() in a design file: governing data-drift key(s) and what it resolves to")
    p_resolve.add_argument("--file", required=True, help="File name in .drift/design/")
    p_resolve.add_argument("--line", type=int, default=None, help="Only var() uses on this line")
    p_resolve.add_argument("--var", default=None, help='Only this param, e.g. "radius" (for the dashed '
                            'form use --var=--radius — argparse treats a bare "--radius" as another flag)')
    p_resolve.add_argument("--unresolved", action="store_true", help="Only uses whose status isn't fully resolved")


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

    if command == "unset":
        return _cmd_unset(args)

    if command == "approve":
        try:
            result = prefs_db.approve_element(args.key, args.param, args.scope)
        except ValueError as exc:
            return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}
        param_desc = args.param or "all current params"
        text = f"Approved {param_desc} on {args.key} at scope={args.scope}"
        return {"kind": "message", "text": text, "data": result}

    if command == "unapprove":
        return _cmd_unapprove(args)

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

    if command == "resolve":
        return _cmd_resolve(args)

    text = f"Error: Unknown elements command: {command!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}


def _cmd_unset(args: argparse.Namespace) -> dict:
    element = _get_by_key(args.key)
    if element is None:
        text = f"Error: element {args.key!r} not found."
        return {"kind": "error", "text": text, "data": {"error": text}}

    removed = elements_db.unset_param(element["id"], args.param)
    if removed is None:
        current = ", ".join(sorted(element["params"])) or "(none)"
        text = f"Error: {args.key} has no param {args.param!r} (current: {current})."
        return {"kind": "error", "text": text, "data": {"error": text}}

    lines = [f"{args.key}: {args.param} unset (was {removed['value']})"]
    notes = []
    if removed["source"] == "scan":
        note = (
            f'came from an inline style="--{args.param}:…" in a design file '
            "— the next scan re-adds it; remove it there."
        )
        lines.append(f"  note: {note}")
        notes.append(note)

    resolved = prefs_db.resolve_all(element["key"], element["role"])
    pref = resolved.get(args.param)
    if pref is not None:
        value, scope = pref
        key_part = f" --key {args.key}" if scope != "global" else ""
        note = (
            f"still resolves to {value} via {scope} pref — "
            f"`drift elements unapprove --param {args.param} --scope {scope}{key_part}`"
        )
        lines.append(f"  note: {note}")
        notes.append(note)

    data = {"key": args.key, "param": args.param, "removed": removed, "notes": notes}
    return {"kind": "lines", "lines": lines, "data": data}


def _cmd_unapprove(args: argparse.Namespace) -> dict:
    scope = args.scope
    if scope != "global" and not args.key:
        text = f"Error: --scope {scope} requires --key."
        return {"kind": "error", "text": text, "data": {"error": text}}
    if scope == "global" and args.key:
        text = "Error: --scope global does not take --key."
        return {"kind": "error", "text": text, "data": {"error": text}}

    try:
        scope_key = prefs_db.scope_key_for(scope, args.key)
    except ValueError as exc:
        return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}

    removed = prefs_db.delete_pref(scope, scope_key, args.param)
    if removed is None:
        suffix = f" on {scope_key}" if scope != "global" else ""
        text = f"Error: no {scope} pref for {args.param!r}{suffix}."
        return {"kind": "error", "text": text, "data": {"error": text}}

    text = f"Unapproved {args.param} at scope={scope} ({scope_key}) (was {removed['value']})"
    return {"kind": "message", "text": text, "data": removed}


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
        if target.complete:
            return f"UNRESOLVED — tag {target.element} or an ancestor"
        return "UNRESOLVED — outer ancestry unknown (built in <script>)"

    resolution = var_scope.resolve(target, bare_name, params_by_key)
    if resolution is not None:
        inherited = ", inherited" if resolution.inherited else ""
        return f"{resolution.value} ({resolution.source} @ {resolution.key}{inherited})"
    if not target.complete:
        return "? (built in <script>; outer ancestry unknown)"

    defined_str = ", ".join(defined_on) if defined_on else "—"
    if with_chain:
        chain_str = " › ".join(target.chain)
        return f"UNRESOLVED (chain {chain_str}; defined on: {defined_str})"
    return f"UNRESOLVED (defined on: {defined_str})"


def _rhs_single_target(target: Target, bare_name: str, params_by_key: ParamsByKey, defined_on: tuple[str, ...]) -> str:
    if not target.chain:
        prefix = "(no data-drift ancestor) " if target.complete else "(ancestry unknown — built in <script>) "
        return prefix + _rhs_tail(target, bare_name, params_by_key, defined_on, with_chain=True)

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
        incomplete_marker = " › ?" if not target.complete else ""
        chain_str = " › ".join(target.chain) + incomplete_marker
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
            "element": target.element, "origin": target.origin, "count": target.count,
            "chain": list(target.chain), "chain_complete": target.complete, "resolved": resolved_json,
        })

    show_candidates = use.match in ("no-match", "unsupported") or not var_scope.governing_keys(use.targets)
    return {
        "line": use.line, "var": use.name, "fallback": use.fallback, "context": use.context,
        "selector": use.selector, "match": use.match, "status": status,
        "defined_on": list(_defined_on(bare_name, params_by_key)),
        "targets": targets_json,
        "candidates": list(report.keys) if show_candidates else [],
    }


def _cmd_resolve(args: argparse.Namespace) -> dict:
    file_name = args.file
    text = _read_design_file(file_name)
    if text is None:
        error_text = f"Error: not found or unreadable in .drift/design/: {file_name}"
        return {"kind": "error", "text": error_text, "data": {"error": error_text}}

    report = var_scope.analyze(text)
    scan_keys = [element.key for element in scan_html(text).elements]
    params_by_key = cmd_quality.params_by_key(_ordered_key_union(report, scan_keys))

    uses = list(report.uses)
    if args.line is not None:
        uses = [use for use in uses if use.line == args.line]
    if args.var:
        wanted_name = args.var[2:] if args.var.startswith("--") else args.var
        uses = [use for use in uses if use.name[2:] == wanted_name]

    # VarScope/Target are NamedTuples of only hashable fields, so `use` itself
    # is a safe, collision-free dict key here (no need for id()).
    statuses = {use: var_scope.use_status(use, params_by_key) for use in uses}
    if args.unresolved:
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

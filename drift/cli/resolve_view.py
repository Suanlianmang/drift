"""
cli/resolve_view.py — formatting for `drift lint --resolve`: for each var() use,
the governing data-drift key(s) and what it resolves to. Pure functions over a
ScopeReport and params_by_key; file and DB access stay in cmd_quality.
"""

from drift.analysis import var_scope
from drift.analysis.var_scope import ParamsByKey, ScopeReport, Target, VarScope

_CANDIDATE_CAP = 6
_NO_TARGET_REASON = {
    "no-match": "matches nothing on the page (JS-added class?)",
    "unsupported": "not checked (nested rule, invalid selector, or browser unavailable)",
}


def ordered_key_union(report: ScopeReport, scan_keys: list[str]) -> list[str]:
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


def format_resolve_use(use: VarScope, params_by_key: ParamsByKey, report: ScopeReport) -> list[str]:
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


def use_to_json(use: VarScope, params_by_key: ParamsByKey, report: ScopeReport, status: str) -> dict:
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

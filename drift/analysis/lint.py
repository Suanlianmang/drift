"""
analysis/lint.py — lint checks over a design file + element state.

Every check takes plain data (HTML text, param dicts, the var_scope report)
and returns LintIssue rows. No DB or browser I/O here.
"""

import re
from dataclasses import dataclass
from typing import NamedTuple

from drift.analysis import var_scope
from drift.analysis.css import find_raw_hex, find_root_custom_properties, parse_custom_properties, regions
from drift.analysis.scan import attribute_values, scan_html
from drift.analysis.var_scope import ParamsByKey, ScopeReport, VarScope

_RE_FONT_WEIGHT = re.compile(r'font-weight\s*:\s*([0-9]{3}|normal|bold)', re.IGNORECASE)
_RE_BANNED_PHRASES_DEFAULT = ("lorem ipsum", "click here", "todo", "fixme")
_MAX_CANDIDATE_KEYS = 6
_RE_MOTION_DECL = re.compile(r'(?<![\w-])(?:transition|animation)(?:-[a-z-]+)?\s*:\s*([^;}]*)', re.IGNORECASE)
_RE_RAW_BEZIER = re.compile(r'cubic-bezier\s*\(', re.IGNORECASE)
_RE_RAW_DURATION = re.compile(r'(?<![\w.-])\d*\.?\d+(?:ms|s)\b', re.IGNORECASE)


def _css_text(text: str) -> str:
    """Only the file's CSS (<style> bodies and style="" values), so page copy and scripts are not linted as CSS."""
    return "\n".join(region.css for region in regions(text))


@dataclass
class LintIssue:
    check: str
    file: str
    message: str
    severity: str = "warn"  # "warn" | "error"


def check_no_raw_hex(text: str, file: str) -> list[LintIssue]:
    """Flag raw hex color literals in CSS (outside custom-property declarations
    and var() fallbacks) and hex-valued attributes like SVG fill="#abc"."""
    issues = []
    for match in find_raw_hex(text, attribute_values(text)):
        issues.append(LintIssue("no-raw-hex", file, f"raw hex color {match!r} — use a token or element param"))
    return issues


def check_no_raw_motion(text: str, file: str) -> list[LintIssue]:
    """Flag raw cubic-bezier() and ms/s duration literals in transition/animation declarations."""
    issues = []
    for decl in _RE_MOTION_DECL.finditer(_css_text(text)):
        value = re.sub(r'var\([^)]*\)', '', decl.group(1))
        if _RE_RAW_BEZIER.search(value):
            issues.append(LintIssue("no-raw-motion", file, "raw cubic-bezier() in transition/animation — use var(--<name>-ease) from the motion element"))
        for dur in _RE_RAW_DURATION.findall(value):
            if float(re.sub(r'[a-z]+$', '', dur, flags=re.IGNORECASE)) == 0:
                continue
            issues.append(LintIssue("no-raw-motion", file, f"raw duration {dur!r} in transition/animation — use var(--<name>-duration) from the motion element"))
    return issues


def check_inline_override(text: str, file: str) -> list[LintIssue]:
    """Flag style="--x:..." on a data-drift element: a per-instance override of the identity's params."""
    issues = []
    for occ in scan_html(text).elements:
        params = parse_custom_properties(occ.inline_style) if occ.inline_style else {}
        if not params:
            continue
        decls = "; ".join(f"--{k}: {v}" for k, v in params.items())
        issues.append(LintIssue(
            "inline-override", file,
            f"inline {decls!r} on {occ.key} overrides the element for this instance only — fork it instead: "
            f"drift elements fork --from {occ.key} --variant <name> --reason \"...\"",
        ))
    return issues


def check_local_root_tokens(text: str, file: str) -> list[LintIssue]:
    """Flag :root-scoped custom properties declared in a file's own <style>.

    These duplicate drift's shared element-param system (data-drift +
    elements.css) instead of sourcing from it, so a global/role-scope theme
    change won't propagate to this file without a manual edit.
    """
    issues = []
    for name in find_root_custom_properties(text):
        issues.append(LintIssue(
            "local-root-token", file,
            f"{name!r} declared in this file's own :root — tag the element with "
            f"data-drift and set it via `elements approve --scope role|global` "
            f"instead, so theme changes propagate without editing this file",
        ))
    return issues


def _suggested_value(fallback: str | None) -> str:
    """The value to suggest registering: the fallback text itself, unless it's
    empty/absent or is itself another var() call — then "<value>" as a stand-in.
    """
    if fallback and not fallback.startswith("var("):
        return fallback
    return "<value>"


class _Hint(NamedTuple):
    keys: tuple[str, ...]          # governing keys (known), source order
    untagged: tuple[str, ...]      # labels of matched elements with no data-drift ancestor
    selector: str                  # first use's selector, or "inline style"
    candidates: tuple[str, ...]    # report.keys, offered only when neither keys nor untagged is known


def _hint(uses: list[VarScope], report: ScopeReport) -> _Hint:
    """Summarize what's known about where a var() use (or every use of one
    bare name) governs from, across all of its matched targets."""
    keys: list[str] = []
    seen_keys: set[str] = set()
    untagged: list[str] = []
    seen_untagged: set[str] = set()
    selector: str | None = None

    for use in uses:
        if selector is None:
            selector = use.selector if use.selector is not None else "inline style"
        for target in use.targets:
            if target.chain:
                key = target.chain[0]
                if key not in seen_keys:
                    seen_keys.add(key)
                    keys.append(key)
            elif target.element not in seen_untagged:
                seen_untagged.add(target.element)
                untagged.append(target.element)

    candidates = report.keys if not keys and not untagged else ()
    return _Hint(keys=tuple(keys), untagged=tuple(untagged), selector=selector or "inline style", candidates=candidates)


def _set_and_approve_commands(key: str, bare_name: str, value_token: str) -> str:
    return (
        f"`drift elements set --key {key} --param {bare_name} --value {value_token}` "
        f"(share: `drift elements approve --key {key} --param {bare_name} --scope role|global`)"
    )


def _hint_tail(hint: _Hint, bare_name: str, value_token: str) -> str:
    """The actionable part of the message — identical whether it's reached
    from check_unregistered_param or check_var_fallback's "otherwise" branch."""
    if hint.keys:
        keys_str = ", ".join(hint.keys)
        tail = (
            f"Set it on {keys_str} (governs `{hint.selector}`): {_set_and_approve_commands(hint.keys[0], bare_name, value_token)}. "
            "Layout values don't belong in var() — hardcode them."
        )
        if hint.untagged:
            tail += f" Also untagged: {', '.join(hint.untagged)}."
        return tail

    if hint.untagged:
        return (
            f"`{hint.selector}` ({hint.untagged[0]}) has no data-drift ancestor, so no drift param reaches it. "
            f'Tag it or an ancestor first (data-drift="role/variant"), then '
            f"{_set_and_approve_commands('<role/variant>', bare_name, value_token)}."
        )

    if hint.candidates:
        capped = hint.candidates[:_MAX_CANDIDATE_KEYS]
        remaining = len(hint.candidates) - len(capped)
        candidates_str = ", ".join(capped) + (f" (+{remaining})" if remaining > 0 else "")
        return (
            f"`{hint.selector}` matched nothing on the page (JS-added class, nested rule, or browser unavailable). "
            f"Set it on the data-drift element whose subtree uses it — one of: {candidates_str}: "
            f"{_set_and_approve_commands('<role/variant>', bare_name, value_token)}."
        )

    return (
        "this file has no data-drift element. "
        f'Tag it or an ancestor first (data-drift="role/variant"), then '
        f"{_set_and_approve_commands('<role/variant>', bare_name, value_token)}."
    )


def _resolved_var_fallback_message(use: VarScope, display_fallback: str, params_by_key: ParamsByKey) -> str:
    bare_name = use.name[2:]
    resolutions = []
    seen_pairs: set[tuple[str, str]] = set()
    for target in use.targets:
        resolution = var_scope.resolve(target, bare_name, params_by_key)
        assert resolution is not None, "use_status must not report 'resolved' unless every target actually resolves"
        pair = (resolution.key, resolution.value)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            resolutions.append(resolution)

    if len(resolutions) == 1:
        definition = f"Already defined via {resolutions[0].key} ({resolutions[0].value})"
    else:
        pairs_text = ", ".join(f"{r.key} ({r.value})" for r in resolutions[:2])
        definition = f"Already defined via {pairs_text}"
    return (
        f"L{use.line} var({use.name}, {display_fallback}) — fallback hides a missing drift param. "
        f"{definition} — delete the fallback."
    )


def check_var_fallback(file: str, params_by_key: ParamsByKey | None, report: ScopeReport) -> list[LintIssue]:
    """Flag every var(--x, <fallback>) in CSS (style blocks + style attrs)."""

    issues = []
    for use in report.uses:
        if use.fallback is None:
            continue
        display_fallback = use.fallback if use.fallback else "(empty)"
        value_token = _suggested_value(use.fallback)

        if params_by_key is not None and var_scope.use_status(use, params_by_key) == "resolved":
            message = _resolved_var_fallback_message(use, display_fallback, params_by_key)
        else:
            tail = _hint_tail(_hint([use], report), use.name[2:], value_token)
            message = (
                f"L{use.line} var({use.name}, {display_fallback}) — fallback hides a missing drift param. "
                f"Remove the fallback and register the value: {tail}"
            )
        issues.append(LintIssue("var-fallback", file, message))
    return issues


def _unregistered_lead_in(hint: _Hint, bare_name: str) -> str:
    if hint.keys:
        return f"no drift param defines {bare_name!r} for this file. "
    if hint.untagged:
        return ""
    return f"no drift param defines {bare_name!r}; "


def check_unregistered_param(file: str, defined_params: set[str], report: ScopeReport) -> list[LintIssue]:
    """Flag every var(--x) used in this file whose bare name `x` isn't defined
    by any drift source reachable from the file's data-drift elements (their
    own params, their role's prefs, or global prefs). One issue per distinct
    name, reported at its first use (by offset) — the message names the
    data-drift key(s) that actually govern it, when that can be worked out.
    """
    assert isinstance(defined_params, set), f"defined_params must be a set: {type(defined_params)!r}"

    uses_by_name: dict[str, list[VarScope]] = {}
    order: list[str] = []
    for use in report.uses:
        assert use.name.startswith("--"), f"VarScope.name must be a custom-property name: {use.name!r}"
        bare_name = use.name[2:]
        if bare_name not in uses_by_name:
            uses_by_name[bare_name] = []
            order.append(bare_name)
        uses_by_name[bare_name].append(use)

    issues = []
    for bare_name in order:
        if bare_name in defined_params:
            continue
        uses = uses_by_name[bare_name]
        first_use = uses[0]
        hint = _hint(uses, report)
        value_token = _suggested_value(first_use.fallback)
        message = f"L{first_use.line} var(--{bare_name}) — {_unregistered_lead_in(hint, bare_name)}{_hint_tail(hint, bare_name, value_token)}"
        issues.append(LintIssue("unregistered-param", file, message))
    return issues


def check_weights(text: str, file: str, max_weights: int = 2) -> list[LintIssue]:
    """Flag more than max_weights distinct font-weight values in one document."""
    weights = {m.group(1).lower() for m in _RE_FONT_WEIGHT.finditer(_css_text(text))}
    if len(weights) > max_weights:
        return [LintIssue("weights", file, f"{len(weights)} distinct font-weight values: {sorted(weights)}")]
    return []


def check_banned_phrase(text: str, file: str, phrases=_RE_BANNED_PHRASES_DEFAULT) -> list[LintIssue]:
    """Flag placeholder/banned phrases left in markup."""
    issues = []
    for phrase in phrases:
        if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE):
            issues.append(LintIssue("banned-phrase", file, f"contains banned phrase {phrase!r}"))
    return issues


def run_all(
    text: str, file: str, report: ScopeReport, defined_params: set[str] | None = None,
    params_by_key: ParamsByKey | None = None,
) -> list[LintIssue]:
    """Run every lint check and return the combined issue list.

    `report` is var_scope.analyze for the same text; with no browser data in
    it the var() checks still run, with generic hints. check_unregistered_param
    needs DB-resolved param names, so it only runs when the caller supplies
    defined_params.
    """
    issues: list[LintIssue] = []
    issues += check_var_fallback(file, params_by_key, report)
    if defined_params is not None:
        issues += check_unregistered_param(file, defined_params, report)
    issues += check_no_raw_hex(text, file)
    issues += check_weights(text, file)
    issues += check_banned_phrase(text, file)
    issues += check_local_root_tokens(text, file)
    issues += check_inline_override(text, file)
    issues += check_no_raw_motion(text, file)
    return issues

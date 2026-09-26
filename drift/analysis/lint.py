"""
analysis/lint.py — pure lint checks over a scanned document + element state.

Every check takes plain data (HTML text, ScanResult, param dicts) already
gathered by the caller and returns LintIssue rows. No file or DB I/O here.
"""

import re
from dataclasses import dataclass

from drift.analysis.normalize import find_raw_hex, find_root_custom_properties, find_var_fallbacks, find_var_uses

_RE_FONT_WEIGHT = re.compile(r'font-weight\s*:\s*([0-9]{3}|normal|bold)', re.IGNORECASE)
_RE_BANNED_PHRASES_DEFAULT = ("lorem ipsum", "click here", "todo", "fixme")


@dataclass
class LintIssue:
    check: str
    file: str
    message: str
    severity: str = "warn"  # "warn" | "error"


def check_no_raw_hex(text: str, file: str) -> list[LintIssue]:
    """Flag raw hex color literals outside of CSS custom-property declarations."""
    issues = []
    for match in find_raw_hex(text):
        issues.append(LintIssue("no-raw-hex", file, f"raw hex color {match!r} — use a token or element param"))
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


def check_var_fallback(text: str, file: str) -> list[LintIssue]:
    """Flag every var(--x, <fallback>) in CSS (style blocks + style attrs)."""
    issues = []
    for fb in find_var_fallbacks(text):
        display_fallback = fb.fallback if fb.fallback else "(empty)"
        value_token = _suggested_value(fb.fallback)
        message = (
            f"L{fb.line} var({fb.name}, {display_fallback}) — fallback hides a missing drift param. "
            f"Remove the fallback and register the value: `drift elements set --key <role/variant> "
            f"--param {fb.name[2:]} --value {value_token}` (then `drift elements approve --key <role/variant> "
            f"--param {fb.name[2:]} --scope role|global` to share it). Layout values don't belong in var() — hardcode them."
        )
        issues.append(LintIssue("var-fallback", file, message))
    return issues


def check_unregistered_param(text: str, file: str, defined_params: set[str]) -> list[LintIssue]:
    """Flag every var(--x) used in this file whose bare name `x` isn't defined
    by any drift source reachable from the file's data-drift elements (their
    own params, their role's prefs, or global prefs). One issue per distinct
    name, reported at its first use (by offset).
    """
    assert isinstance(defined_params, set), f"defined_params must be a set: {type(defined_params)!r}"

    issues = []
    seen: set[str] = set()
    for use in find_var_uses(text):
        assert use.name.startswith("--"), f"VarUse.name must be a custom-property name: {use.name!r}"
        bare_name = use.name[2:]
        if bare_name in seen or bare_name in defined_params:
            continue
        seen.add(bare_name)
        value_token = _suggested_value(use.fallback)
        message = (
            f"L{use.line} var(--{bare_name}) — no drift param defines {bare_name!r} for this file's "
            f"data-drift elements (element params, role or global prefs), so it renders only via a "
            f"fallback or not at all. Register it on the data-drift element whose subtree uses it: "
            f"`drift elements set --key <role/variant> --param {bare_name} --value {value_token}` "
            f"(then `drift elements approve --key <role/variant> --param {bare_name} --scope role|global` "
            f"to share it). Layout values don't belong in var() — hardcode them."
        )
        issues.append(LintIssue("unregistered-param", file, message))
    return issues


def check_weights(text: str, file: str, max_weights: int = 2) -> list[LintIssue]:
    """Flag more than max_weights distinct font-weight values in one document."""
    weights = {m.group(1).lower() for m in _RE_FONT_WEIGHT.finditer(text)}
    if len(weights) > max_weights:
        return [LintIssue("weights", file, f"{len(weights)} distinct font-weight values: {sorted(weights)}")]
    return []


def check_banned_phrase(text: str, file: str, phrases=_RE_BANNED_PHRASES_DEFAULT) -> list[LintIssue]:
    """Flag placeholder/banned phrases left in markup."""
    lowered = text.lower()
    issues = []
    for phrase in phrases:
        if phrase in lowered:
            issues.append(LintIssue("banned-phrase", file, f"contains banned phrase {phrase!r}"))
    return issues


def check_token_only(text: str, file: str, raw_px_pattern: str = r'\b\d+px\b') -> list[LintIssue]:
    """Flag raw pixel literals that should be a spacing/size token instead."""
    issues = []
    for match in re.finditer(raw_px_pattern, text):
        issues.append(LintIssue("token-only", file, f"raw literal {match.group(0)!r} — use a spacing token"))
    return issues


def run_all(text: str, file: str, defined_params: set[str] | None = None) -> list[LintIssue]:
    """Run every lint check and return the combined issue list.

    element-declared and param-hardcoded checks were removed here: run_scan
    auto-registers every scanned data-drift identity (get_or_create_element)
    and adopts inline overrides (replace_scanned_params) before lint ever
    runs, so both checks could structurally only ever fire on a file that
    hasn't been scanned yet — scanning already resolves what they'd flag.

    check_unregistered_param needs DB-resolved param names, so it only runs
    when the caller supplies defined_params — this function stays pure
    (no DB access) either way.
    """
    issues: list[LintIssue] = []
    issues += check_var_fallback(text, file)
    if defined_params is not None:
        issues += check_unregistered_param(text, file, defined_params)
    issues += check_no_raw_hex(text, file)
    issues += check_weights(text, file)
    issues += check_banned_phrase(text, file)
    issues += check_local_root_tokens(text, file)
    return issues

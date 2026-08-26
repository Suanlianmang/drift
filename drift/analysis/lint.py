"""
analysis/lint.py — pure lint checks over a scanned document + element state.

Every check takes plain data (HTML text, ScanResult, param dicts) already
gathered by the caller and returns LintIssue rows. No file or DB I/O here.
"""

import re
from dataclasses import dataclass

from drift.analysis.normalize import find_raw_hex
from drift.analysis.scan import ScanResult

_RE_STYLE_ATTR = re.compile(r'style=["\']([^"\']*)["\']', re.IGNORECASE)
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


def check_element_declared(scan: ScanResult, file: str, known_keys: set[str]) -> list[LintIssue]:
    """Flag data-drift identities referencing a role/variant not in the known element set."""
    issues = []
    for element in scan.elements:
        if element.key not in known_keys:
            issues.append(
                LintIssue("element-declared", file, f"data-drift={element.key!r} has no registered element identity")
            )
    return issues


def check_param_hardcoded(scan: ScanResult, file: str, managed_params: set[str]) -> list[LintIssue]:
    """Flag an inline style override of a param name known to be managed via elements.css.

    Suggests a fork rather than silently allowing per-instance drift.
    """
    issues = []
    for element in scan.elements:
        if not element.inline_style:
            continue
        for prop_name in managed_params:
            if re.search(rf'--{re.escape(prop_name)}\s*:', element.inline_style):
                issues.append(
                    LintIssue(
                        "param-hardcoded", file,
                        f"{element.key!r} overrides managed param --{prop_name} inline — fork instead?",
                    )
                )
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


def run_all(text: str, scan: ScanResult, file: str, known_keys: set[str],
            managed_params: set[str]) -> list[LintIssue]:
    """Run every lint check and return the combined issue list."""
    issues: list[LintIssue] = []
    issues += check_no_raw_hex(text, file)
    issues += check_element_declared(scan, file, known_keys)
    issues += check_param_hardcoded(scan, file, managed_params)
    issues += check_weights(text, file)
    issues += check_banned_phrase(text, file)
    return issues

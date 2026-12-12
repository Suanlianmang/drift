"""
analysis/scan.py — extract element identities, includes, and overrides from
design HTML markup. Pure: scan_html(text) -> ScanResult. Callers own file I/O.

data-drift identities are found both in markup attributes and inside
<script> bodies (three JS forms: an attr-in-string like innerHTML/template
literal/outerHTML, `.setAttribute('data-drift', '...')`, and
`.dataset.drift = '...'`) — see find_script_drift_keys.
"""

import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser

_RE_COMPONENT_REL = "drift-component"

_RE_SCRIPT_DRIFT_ATTR = re.compile(r"""(?<![\w-])data-drift\s*=\s*\\?(["'])([^"'`\\\n]*)\\?\1""")
_RE_SCRIPT_SET_ATTR = re.compile(r"""\.setAttribute\(\s*(["'`])data-drift\1\s*,\s*(["'`])([^"'`\\\n]*)\2\s*\)""")
_RE_SCRIPT_DATASET = re.compile(r"""\.dataset\.drift\s*=\s*(["'`])([^"'`\\\n]*)\1""")


@dataclass
class ElementOccurrence:
    role: str
    variant: str
    key: str
    has_inline_override: bool
    inline_style: str | None
    in_script: bool = False


@dataclass
class ScanResult:
    elements: list[ElementOccurrence] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    tag_count: int = 0
    text_tokens: list[str] = field(default_factory=list)


def _occurrence(value: str, style: str | None, in_script: bool) -> ElementOccurrence | None:
    """Build one ElementOccurrence from a raw "role/variant" value, or None if
    either half is empty. Shared by the markup and script extraction paths.
    """
    if "/" not in value:
        return None
    role, _, variant = value.partition("/")
    role = role.strip()
    variant = variant.strip()
    if not role or not variant:
        return None
    return ElementOccurrence(
        role=role,
        variant=variant,
        key=f"{role}/{variant}",
        has_inline_override=bool(style and style.strip()),
        inline_style=style if (style and style.strip()) else None,
        in_script=in_script,
    )


def _preceded_by_attribute_selector_bracket(script: str, index: int) -> bool:
    """True if the nearest non-whitespace char before `index` is "[" — i.e.
    this data-drift text sits inside a CSS attribute-selector string like
    `'[data-drift="role/variant"]'` (built for querySelector/textContent),
    not a live assignment or markup string. Doesn't need to run to `index`'s
    end since `_RE_SCRIPT_DRIFT_ATTR` always starts its match at "data-drift".
    """
    pos = index - 1
    while pos >= 0 and script[pos].isspace():
        pos -= 1
    return pos >= 0 and script[pos] == "["


def find_script_drift_keys(script: str) -> list[str]:
    """Raw data-drift values found in one <script> body, in source order (by
    match start) across the three JS forms. Values containing "${" (an
    interpolated template-literal key) are dropped — only literal keys are
    scanned. No key charset validation here; that happens downstream.

    Known limitations: a `data-drift="..."` built as a CSS attribute selector
    (`'[data-drift="role/variant"]'`, e.g. for querySelector) is excluded, but
    one written inside a `//` line comment is not — it still gets scanned as
    if live.
    """
    matches = []
    for m in _RE_SCRIPT_DRIFT_ATTR.finditer(script):
        if _preceded_by_attribute_selector_bracket(script, m.start()):
            continue
        matches.append((m.start(), m.group(2)))
    for m in _RE_SCRIPT_SET_ATTR.finditer(script):
        matches.append((m.start(), m.group(3)))
    for m in _RE_SCRIPT_DATASET.finditer(script):
        matches.append((m.start(), m.group(2)))
    matches.sort(key=lambda pair: pair[0])
    return [value for _, value in matches if "${" not in value]


def _parse(text: str) -> LexborHTMLParser:
    return LexborHTMLParser(text)


def scan_html(text: str) -> ScanResult:
    """Parse one HTML document's text and return its ScanResult: data-drift
    identities (markup and <script> bodies, document order), drift-component
    includes, element count, and lowercased text tokens (for shingling).

    Pure function: no file access, no DB access. Never raises on malformed markup.
    """
    assert isinstance(text, str), f"text must be str: {type(text)!r}"
    tree = _parse(text)
    result = ScanResult()
    if tree.root is None:
        return result

    for node in tree.root.traverse():
        result.tag_count += 1
        attrs = node.attributes
        drift_attr = attrs.get("data-drift")
        if drift_attr:
            occurrence = _occurrence(drift_attr, attrs.get("style"), in_script=False)
            if occurrence is not None:
                result.elements.append(occurrence)
        if node.tag == "link" and (attrs.get("rel") or "").strip().lower() == _RE_COMPONENT_REL and attrs.get("href"):
            result.includes.append(attrs["href"])
        if node.tag == "script":
            for value in find_script_drift_keys(node.text(deep=True) or ""):
                occurrence = _occurrence(value, None, in_script=True)
                if occurrence is not None:
                    result.elements.append(occurrence)

    result.text_tokens = [token.lower() for token in (tree.root.text(separator=" ") or "").split()]
    return result


def attribute_values(text: str) -> list[str]:
    """Every attribute value in the document except style="" (that one is CSS)."""
    tree = _parse(text)
    if tree.root is None:
        return []
    return [value for node in tree.root.traverse() for name, value in node.attributes.items()
            if value and name != "style"]


_SHINGLE_SIZE = 5


def shingle(tokens: list[str], size: int = _SHINGLE_SIZE) -> set[str]:
    """Return the set of size-gram shingles (joined token windows) from a token list.

    Used for cross-file near-duplicate detection (P8). Pure, no I/O.
    """
    assert isinstance(tokens, list), f"tokens must be a list: {type(tokens)!r}"
    assert size > 0, f"size must be positive: {size}"

    if len(tokens) < size:
        return {" ".join(tokens)} if tokens else set()

    shingles: set[str] = set()
    last_start = len(tokens) - size
    for start in range(last_start + 1):
        shingles.add(" ".join(tokens[start:start + size]))
    return shingles


def structural_signature(result: ScanResult) -> str:
    """A cheap structural fingerprint: tag count + sorted element keys + include list.

    Two files with the same signature are very likely visually identical
    structure; used as a fast pre-filter before the full shingle Jaccard (P8).
    """
    parts = [
        str(result.tag_count),
        ",".join(sorted(e.key for e in result.elements)),
        ",".join(sorted(result.includes)),
    ]
    return "|".join(parts)

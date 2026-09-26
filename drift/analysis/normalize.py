"""analysis/normalize.py — string normalization shared by lint + rule promotion."""

import re

_RE_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_RE_WHITESPACE = re.compile(r"\s+")
_RE_CUSTOM_PROP_DECL = re.compile(r"--[\w-]+\s*:\s*[^;]*;?")
_RE_STYLE_CUSTOM_PROP = re.compile(r'--([\w-]+)\s*:\s*([^;]+);?')
_RE_ROOT_BLOCK = re.compile(r":root\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
_RE_CUSTOM_PROP_NAME = re.compile(r"(--[\w-]+)\s*:")


def normalize_value(value: str) -> str:
    """Lowercase + collapse whitespace, for comparing delta to_val strings."""
    assert isinstance(value, str), f"value must be str: {type(value)!r}"
    return _RE_WHITESPACE.sub(" ", value.strip().lower())


def normalize_target(target: str) -> str:
    """Normalize a delta target string the same way, kept as a separate name
    so callers state intent even though the transform is identical today."""
    return normalize_value(target)


def find_raw_hex(text: str) -> list[str]:
    """Return every raw hex color literal found in a string.

    Excludes hex values that appear as the value of a CSS custom-property
    declaration (--name: #hex;) — that's the token *definition* itself
    (e.g. tokens.css), not a raw-hex violation. Only hex values used
    directly outside of a token declaration are flagged by the no-raw-hex
    lint rule (analysis/lint.py's check_no_raw_hex).
    """
    excluded_spans = [m.span() for m in _RE_CUSTOM_PROP_DECL.finditer(text)]
    return [
        m.group(0) for m in _RE_HEX.finditer(text)
        if not any(start <= m.start() < end for start, end in excluded_spans)
    ]


def find_root_custom_properties(text: str) -> list[str]:
    """Return every custom-property name declared inside a `:root { ... }` block.

    A `:root`-scoped custom property declared in a design file's own <style>
    duplicates what drift's shared element-param system (data-drift +
    elements.css — server/inline.py's inject_elements_css) is meant to own,
    so a global/role-scope theme change won't propagate to this file. Flagged
    by lint.py's check_local_root_tokens.
    """
    names = []
    for block in _RE_ROOT_BLOCK.finditer(text):
        names.extend(m.group(1) for m in _RE_CUSTOM_PROP_NAME.finditer(block.group(1)))
    return names


def is_hex_color(value: str) -> bool:
    """True if value looks like a #rgb/#rrggbb/#rrggbbaa literal."""
    return bool(_RE_HEX.fullmatch(value.strip()))


def parse_custom_properties(style: str) -> dict[str, str]:
    """Parse a `style="--name: value; --other: value2"` attribute into a dict.

    Pure string parsing shared by the scanner (cmd_quality.py's run_scan
    reads a data-drift element's inline style override) — this belongs
    here, not inline in the CLI layer, for the same reason scan_html does:
    it's parsing, not orchestration.
    """
    return {m.group(1): m.group(2).strip() for m in _RE_STYLE_CUSTOM_PROP.finditer(style)}

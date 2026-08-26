"""analysis/normalize.py — string normalization shared by lint + rule promotion."""

import re

_RE_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_RE_WHITESPACE = re.compile(r"\s+")


def normalize_value(value: str) -> str:
    """Lowercase + collapse whitespace, for comparing delta to_val strings."""
    assert isinstance(value, str), f"value must be str: {type(value)!r}"
    return _RE_WHITESPACE.sub(" ", value.strip().lower())


def normalize_target(target: str) -> str:
    """Normalize a delta target string the same way, kept as a separate name
    so callers state intent even though the transform is identical today."""
    return normalize_value(target)


def find_raw_hex(text: str) -> list[str]:
    """Return every raw hex color literal found in a string."""
    return _RE_HEX.findall(text)


def is_hex_color(value: str) -> bool:
    """True if value looks like a #rgb/#rrggbb/#rrggbbaa literal."""
    return bool(_RE_HEX.fullmatch(value.strip()))

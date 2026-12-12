"""
analysis/variant_ids.py — parse plain variant ids from user text.

Variant ids are plain integers. The old "type:id" form is refused with a
message that names the plain form.
"""

import re

MAX_COMPARE = 4

_PLAIN = re.compile(r"^\d+$")
_TYPED = re.compile(r"^(?:screen|component|flow):(\d+)$")


def parse_variant_id(text: str) -> int:
    """One plain variant id. ValueError (with a message for the user) otherwise."""
    text = text.strip()
    if _PLAIN.match(text) and int(text) > 0:
        return int(text)
    typed = _TYPED.match(text)
    if typed:
        raise ValueError(f"'{text}' is a type:id form; variant ids are plain now: use {int(typed.group(1))}")
    raise ValueError(f"'{text}' is not a variant id")


def parse_variant_ids(text: str, max_n: int = MAX_COMPARE) -> list[int]:
    """Comma-separated plain variant ids, 1..max_n of them. Duplicates are kept."""
    items = [item for item in text.split(",") if item.strip()]
    ids = [parse_variant_id(item) for item in items]
    if not 1 <= len(ids) <= max_n:
        raise ValueError(f"give 1-{max_n} variant ids")
    return ids

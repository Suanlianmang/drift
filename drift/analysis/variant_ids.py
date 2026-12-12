"""
analysis/variant_ids.py — parse plain variant ids from user text.

Variant ids are plain integers. The old "type:id" form is refused with a
message that names the plain form.
"""

import re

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

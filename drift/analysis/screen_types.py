"""
analysis/screen_types.py — pure parsers for screen type names and sizes. No I/O.
"""

import re

NAME_MAX: int = 40
SIZE_MAX: int = 10000
NAME_ERROR = "screen type names use a-z, 0-9 and -, start with a letter or digit, at most 40 characters."
SIZE_ERROR = "size must be <W>x<H> with whole numbers 1-10000, e.g. 375x667."

_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
_SIZE_RE = re.compile(r"(\d+)x(\d+)")


def check_name(text: str) -> str:
    """Return text unchanged when it is a valid screen type name, else ValueError(NAME_ERROR)."""
    if len(text) > NAME_MAX or not _NAME_RE.fullmatch(text):
        raise ValueError(NAME_ERROR)
    return text


def parse_size(text: str) -> tuple[int, int]:
    """'375x667' -> (375, 667); ValueError(SIZE_ERROR) unless both are whole numbers 1..SIZE_MAX."""
    m = _SIZE_RE.fullmatch(text)
    if m is None:
        raise ValueError(SIZE_ERROR)
    width, height = int(m.group(1)), int(m.group(2))
    if not (1 <= width <= SIZE_MAX and 1 <= height <= SIZE_MAX):
        raise ValueError(SIZE_ERROR)
    return width, height

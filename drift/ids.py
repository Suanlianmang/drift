"""
ids.py — the ONLY source of randomness in the codebase.

Used to build collision-safe filename suffixes (copied variant files,
screenshot files, measurement tokens). Nothing outside this module calls
`secrets` or `random` directly.
"""

import secrets

_SUFFIX_LENGTH = 6


def suffix() -> str:
    """Return a short random hex string suitable for a filename suffix."""
    value = secrets.token_hex(_SUFFIX_LENGTH // 2)
    assert len(value) == _SUFFIX_LENGTH, f"unexpected suffix length: {value!r}"
    return value


def token() -> str:
    """Return a longer random hex token, e.g. for measurement handoff URLs."""
    return secrets.token_hex(16)

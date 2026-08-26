"""
clock.py — the ONLY source of "current time" in the codebase.

Nothing outside this module calls datetime.now() / time.time() directly.
That keeps every timestamp in the system swappable in tests.
"""

from datetime import datetime, timezone


def now() -> str:
    """Return the current UTC time as an ISO-8601 string, second precision."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

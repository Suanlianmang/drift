"""
clock.py — the ONLY source of "current time" in the codebase.

Nothing outside this module calls datetime.now() / time.time() directly.
That keeps every timestamp in the system swappable in tests.
"""

from datetime import datetime, timezone


def now() -> str:
    """The current UTC time as "YYYY-MM-DD HH:MM:SS": the same text as SQLite's datetime('now'),
    which the schema uses for column defaults, so stamps from both sort together."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

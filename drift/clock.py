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


def to_epoch(text: str) -> float:
    """Epoch seconds for a stamp written by now() or SQLite's datetime('now') (both UTC)."""
    assert text, "stamp must not be empty"
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def ago(text: str) -> str:
    """Readable age of a stamp: "<1m ago", "5m ago", "2h ago", "3d ago"."""
    seconds = int(datetime.now(timezone.utc).timestamp() - to_epoch(text))
    if seconds < 60:
        return "<1m ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"

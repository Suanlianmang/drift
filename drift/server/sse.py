"""
server/sse.py — SSE client registry + design-dir change watcher.

Emits `design:["a.html",...]` (changed paths) on design file changes,
`reload` after API mutations and `elements` on element/param writes. The client swaps the elements.css href with a cache-buster on
`elements` instead of reloading the page — the ripple lands without losing
scroll position (D10).
"""

import json
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_clients: list = []

_POLL_INTERVAL_SECONDS = 1
_PING_INTERVAL_SECONDS = 1


def register(wfile) -> None:
    with _lock:
        _clients.append(wfile)


def unregister(wfile) -> None:
    with _lock:
        if wfile in _clients:
            _clients.remove(wfile)


def broadcast(event: str) -> None:
    """Send an SSE event to every connected client, dropping dead ones."""
    assert event, "event must not be empty"
    with _lock:
        snapshot = list(_clients)

    dead = []
    for wfile in snapshot:
        try:
            wfile.write(f"data: {event}\n\n".encode("utf-8"))
            wfile.flush()
        except OSError:
            dead.append(wfile)

    if dead:
        with _lock:
            for wfile in dead:
                if wfile in _clients:
                    _clients.remove(wfile)


def changed_files(old: dict[str, float], new: dict[str, float], root: Path) -> list[str]:
    """Paths added, removed or with a different mtime, relative to root, posix, sorted."""
    keys = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    return sorted(Path(k).relative_to(root).as_posix() for k in keys)


def design_message(files: list[str]) -> str:
    assert files, "files must not be empty"
    return "design:" + json.dumps(files)


def _scan(design_dir: Path) -> dict[str, float]:
    current: dict[str, float] = {}
    if design_dir.exists():
        for entry in design_dir.rglob("*"):
            if entry.is_file():
                try:
                    current[str(entry)] = entry.stat().st_mtime
                except OSError:
                    pass
    return current


def watch_design_dir(design_dir_getter, stop_event: threading.Event) -> None:
    """Background loop: polls the design dir every second, broadcasts the changed paths.

    design_dir_getter is a zero-arg callable (not a bound Path) so the watched
    directory can change if paths.configure() is called again mid-run (tests);
    a changed directory re-seeds silently. The first scan seeds, no broadcast.
    """
    watched: Path | None = None
    mtimes: dict[str, float] = {}

    while not stop_event.is_set():
        try:
            design_dir: Path = design_dir_getter()
            current = _scan(design_dir)
            if design_dir != watched:
                watched = design_dir
            else:
                files = changed_files(mtimes, current, design_dir)
                if files:
                    broadcast(design_message(files))
            mtimes = current
        except Exception:
            # Watcher must never crash the server thread.
            pass
        stop_event.wait(_POLL_INTERVAL_SECONDS)

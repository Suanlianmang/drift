"""Server liveness via flock on the per-project .drift/server.pid (d-007, d-008)."""

import fcntl
import json
import os
from typing import NamedTuple

from drift import paths


class LiveServer(NamedTuple):
    pid: int | None   # None: lock held but server.pid still empty (server starting)
    port: int | None  # None: server.json missing or unreadable


def live_server() -> LiveServer | None:
    """Return the live server for this project, or None.

    Live iff another process holds flock on server.pid. When nobody does,
    stale server.pid / server.json are removed.
    """
    try:
        fd = os.open(paths.PID_FILE, os.O_RDONLY)
    except FileNotFoundError:
        paths.SERVER_INFO_FILE.unlink(missing_ok=True)
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return _read_live(fd)
        paths.PID_FILE.unlink(missing_ok=True)
        paths.SERVER_INFO_FILE.unlink(missing_ok=True)
        return None
    finally:
        os.close(fd)


def _read_live(fd: int) -> LiveServer:
    text = os.read(fd, 64).decode(errors="replace").strip()
    if not text:
        return LiveServer(pid=None, port=None)
    if not text.isascii() or not text.isdigit() or int(text) <= 0:
        raise ValueError(f"server.pid holds {text!r}, not a pid")
    pid = int(text)
    assert pid > 0, "pid must be positive"
    return LiveServer(pid=pid, port=_read_port())


def _read_port() -> int | None:
    try:
        port = json.loads(paths.SERVER_INFO_FILE.read_text())["port"]
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        return None
    return port

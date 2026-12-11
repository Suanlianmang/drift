"""Server liveness via flock on the per-project .drift/server.pid (d-007, d-008)."""

import fcntl
import json
import os
import time
from typing import Callable, NamedTuple

from drift import paths


LOCK_TRIES = 20          # non-blocking lock attempts
LOCK_RETRY_SECONDS = 0.05
INODE_TRIES = 5          # reopen attempts when server.pid was unlinked under us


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


def acquire_server_lock(sleep: Callable[[float], None] = time.sleep) -> int | None:
    """Lock server.pid for this process and write our pid in it.

    Returns the open fd holding LOCK_EX, or None when another process
    holds the lock (a live server). Retries briefly while a live_server()
    probe holds the lock, and reopens when a probe unlinked the file we
    opened, so the lock always sits on the visible server.pid.
    """
    for _ in range(INODE_TRIES):
        fd = os.open(paths.PID_FILE, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            if not _lock_with_retry(fd, sleep):
                os.close(fd)
                return None
            if _is_visible_file(fd):
                os.ftruncate(fd, 0)
                os.write(fd, str(os.getpid()).encode())
                assert fd >= 0, "fd must be valid"
                assert os.getpid() > 0, "pid must be positive"
                return fd
            os.close(fd)
        except BaseException:
            os.close(fd)
            raise
    raise RuntimeError("server.pid kept being replaced; could not lock it")


def _lock_with_retry(fd: int, sleep: Callable[[float], None]) -> bool:
    for _ in range(LOCK_TRIES):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            sleep(LOCK_RETRY_SECONDS)
    return False


def _is_visible_file(fd: int) -> bool:
    try:
        return os.fstat(fd).st_ino == os.stat(paths.PID_FILE).st_ino
    except FileNotFoundError:
        return False

"""
paths.py — the ONLY source of filesystem paths in the codebase.

Every path constant here is resolved relative to a "current working
directory" (the host project root). Call configure(cwd) once, before any
other drift function runs, to point every constant at a different project
(tests use this to target a scratch directory or :memory: DB).
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Install-time constants — never change with configure(cwd)
# ---------------------------------------------------------------------------

INSTALL_DIR = Path.home() / ".drift"
LIB_DIR     = INSTALL_DIR / "lib"
BIN_DIR     = INSTALL_DIR / "bin"
TEMPLATE_PATH = LIB_DIR / "drift" / "data" / "system.md"

# ---------------------------------------------------------------------------
# Project-relative constants — reset by configure(cwd)
# ---------------------------------------------------------------------------

DRIFT_DIR       = Path.cwd() / ".drift"
DB_PATH         = DRIFT_DIR / "design.db"
DESIGN_DIR      = DRIFT_DIR / "design"
SCREENSHOTS_DIR = DRIFT_DIR / "screenshots"
SYSTEM_MD_PATH  = DRIFT_DIR / "system.md"
PID_FILE         = DRIFT_DIR / "server.pid"
SERVER_INFO_FILE = DRIFT_DIR / "server.json"  # {"pid":, "port":, "js_nonce":} for the live server


def configure(cwd: str | Path) -> None:
    """Reset every project-relative path constant to be relative to cwd.

    Call before any other drift function. Tests call this with a scratch
    directory; the CLI and server call it with Path.cwd() at startup.
    """
    global DRIFT_DIR, DB_PATH, DESIGN_DIR, SCREENSHOTS_DIR, SYSTEM_MD_PATH, PID_FILE, SERVER_INFO_FILE

    cwd = Path(cwd)
    assert cwd.is_absolute(), f"cwd must be absolute: {str(cwd)!r}"

    DRIFT_DIR       = cwd / ".drift"
    DB_PATH         = DRIFT_DIR / "design.db"
    DESIGN_DIR      = DRIFT_DIR / "design"
    SCREENSHOTS_DIR = DRIFT_DIR / "screenshots"
    SYSTEM_MD_PATH  = DRIFT_DIR / "system.md"
    PID_FILE         = DRIFT_DIR / "server.pid"
    SERVER_INFO_FILE = DRIFT_DIR / "server.json"

    assert DB_PATH.parent == DRIFT_DIR, "DB_PATH must live under DRIFT_DIR"
    assert DESIGN_DIR.parent == DRIFT_DIR, "DESIGN_DIR must live under DRIFT_DIR"
    assert PID_FILE.parent == DRIFT_DIR, "PID_FILE must live under DRIFT_DIR"
    assert SERVER_INFO_FILE.parent == DRIFT_DIR, "SERVER_INFO_FILE must live under DRIFT_DIR"

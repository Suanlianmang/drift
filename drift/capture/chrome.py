"""
capture/chrome.py — the ONLY subprocess spawn in the codebase.

Everything that needs headless Chrome (screenshot, measure, compare) calls
run_chrome(). Nothing else in drift calls subprocess.run / Popen directly.
"""

import os
import shutil
import subprocess
from pathlib import Path

_CHROME_CANDIDATES = [
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]


def find_chrome() -> str | None:
    """Locate a Chrome/Chromium binary on PATH or in common install locations."""
    for candidate in _CHROME_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
        found = shutil.which(candidate)
        if found:
            return found
    return None


def _spawn(args: list[str], url: str, timeout: int) -> subprocess.CompletedProcess:
    """Run headless Chrome with `args` against `url`. The only subprocess.run in drift."""
    assert url, "url must not be empty"

    chrome = find_chrome()
    if chrome is None:
        raise FileNotFoundError("Chrome/Chromium not found. Install Google Chrome and retry.")

    # --no-sandbox disables Chrome's own process sandbox — only needed when
    # running as root (common in CI/containers, where the sandbox setuid
    # helper refuses to run), not a blanket downgrade for local rendering.
    running_as_root = hasattr(os, "geteuid") and os.geteuid() == 0
    cmd = [
        chrome,
        "--headless=new",
        *(["--no-sandbox"] if running_as_root else []),
        "--disable-gpu",
        *args,
        url,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        # Caught here, not left to propagate: every caller (cli/cmd_top.py's
        # screenshot/compare, capture/bbox.py's measure pass) already checks
        # result.returncode != 0 and surfaces result.stderr — a failure-shaped
        # CompletedProcess keeps that seam intact instead of requiring every
        # caller to also catch TimeoutExpired. 124 is the conventional
        # timeout exit code (matches the `timeout` coreutil).
        return subprocess.CompletedProcess(cmd, returncode=124, stdout="", stderr=f"Chrome timed out after {timeout}s")
    assert result is not None, "subprocess.run returned None"
    return result


def run_chrome(url: str, out: Path, width: int, height: int,
               extra: list[str] | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    """Run headless Chrome to screenshot `url` at width x height into `out`.

    capture/bbox.py, cli/cmd_top.py (screenshot) and server/api.py (compare)
    all call this, never subprocess directly.
    """
    assert width > 0, f"width must be positive: {width}"
    assert height > 0, f"height must be positive: {height}"
    return _spawn([f"--window-size={width},{height}", f"--screenshot={out}", *(extra or [])], url, timeout)


def dump_dom(url: str, width: int = 1280, height: int = 800,
             extra: list[str] | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    """Run headless Chrome and return the serialized DOM of `url` in `.stdout`.

    A virtual-time budget lets module scripts finish before the dump, unless
    `extra` already sets one. Writes no file.
    """
    assert width > 0, f"width must be positive: {width}"
    assert height > 0, f"height must be positive: {height}"
    extra = extra or []
    budget = [] if any(a.startswith("--virtual-time-budget=") for a in extra) else ["--virtual-time-budget=5000"]
    return _spawn([f"--window-size={width},{height}", "--dump-dom", *budget, *extra], url, timeout)

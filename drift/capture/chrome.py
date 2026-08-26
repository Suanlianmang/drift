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


def run_chrome(url: str, out: Path, width: int, height: int,
               extra: list[str] | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    """Run headless Chrome to screenshot `url` at width x height into `out`.

    The single process-spawn seam in the codebase — capture/bbox.py,
    cli/cmd_top.py (screenshot), and server/api.py (compare) all call this,
    never subprocess directly.
    """
    assert url, "url must not be empty"
    assert width > 0, f"width must be positive: {width}"
    assert height > 0, f"height must be positive: {height}"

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
        f"--window-size={width},{height}",
        f"--screenshot={out}",
        *(extra or []),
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

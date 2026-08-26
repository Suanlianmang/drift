"""
capture/chrome.py — the ONLY subprocess spawn in the codebase.

Everything that needs headless Chrome (screenshot, measure, compare) calls
run_chrome(). Nothing else in drift calls subprocess.run / Popen directly.
"""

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

    cmd = [
        chrome,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        f"--window-size={width},{height}",
        f"--screenshot={out}",
        *(extra or []),
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    assert result is not None, "subprocess.run returned None"
    return result

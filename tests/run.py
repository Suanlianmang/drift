"""
tests/run.py — run every test module in its own process, concurrently.

Usage: uv run python tests/run.py [module ...]
Module names may be given as `test_flow_links`, `tests.test_flow_links` or a path.
Each module runs as `python -m unittest tests.<module>`; modules use their own temp
project dirs and free ports, so they do not share state. Exit code is non-zero when
any module fails.
"""

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent


def module_names(args):
    if args:
        return [Path(a.replace(".", "/")).stem if a.endswith(".py") else a.split(".")[-1] for a in args]
    return sorted(p.stem for p in TESTS_DIR.glob("test_*.py"))


def run_module(name):
    start = time.monotonic()
    res = subprocess.run([sys.executable, "-m", "unittest", f"tests.{name}"], cwd=REPO,
                         capture_output=True, text=True)
    return name, res.returncode, time.monotonic() - start, res.stdout + res.stderr


def summary_line(output):
    # unittest prints "Ran N tests in Xs" then OK / FAILED (...).
    lines = [line for line in output.strip().splitlines() if line.strip()]
    ran = next((line for line in lines if line.startswith("Ran ")), "no result")
    return f"{ran}; {lines[-1] if lines else ''}"


def main():
    names = module_names(sys.argv[1:])
    for name in names:
        if not (TESTS_DIR / f"{name}.py").exists():
            print(f"unknown test module: {name}", file=sys.stderr)
            return 2
    workers = max(1, min(os.cpu_count() or len(names), len(names)))
    wall_start = time.monotonic()
    results = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Longest-first would help but needs history; as-submitted order is enough.
        for name, code, seconds, output in pool.map(run_module, names):
            status = "ok  " if code == 0 else "FAIL"
            print(f"{status} {name:28s} {seconds:6.1f}s  {summary_line(output)}", flush=True)
            results.append((name, code, output))
    failed = [r for r in results if r[1] != 0]
    for name, _, output in failed:
        print(f"\n===== {name} =====\n{output}")
    print(f"\n{len(results) - len(failed)}/{len(results)} modules passed in {time.monotonic() - wall_start:.1f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

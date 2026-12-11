"""Acceptance tests for t-001: uv project (lockfile + pinned Python)."""
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _git(*args):
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)


def _is_ignored(path):
    # check-ignore exits 0 when ignored, 1 when not.
    return _git("check-ignore", "-q", path).returncode == 0


class UvProjectFilesTest(unittest.TestCase):
    def test_python_version_pinned_and_not_ignored(self):
        # A fresh clone only gets the 3.11 pin if .python-version is not
        # gitignored; the unrelated .evl/ entry must stay ignored.
        self.assertFalse(_is_ignored(".python-version"), ".python-version is gitignored")
        self.assertEqual((REPO / ".python-version").read_text().strip(), "3.11")
        self.assertTrue(_is_ignored(".evl/state"), ".evl/ entry was dropped from .gitignore")

    def test_lockfile_present_not_ignored_no_runtime_deps(self):
        # uv.lock must ship with the repo and describe only drift itself (d-004).
        lock = REPO / "uv.lock"
        self.assertTrue(lock.is_file(), "uv.lock missing")
        self.assertFalse(_is_ignored("uv.lock"), "uv.lock is gitignored")
        pyproject = tomllib.loads((REPO / "pyproject.toml").read_text())
        self.assertEqual(pyproject["project"]["dependencies"], [])
        packages = tomllib.loads(lock.read_text())["package"]
        self.assertEqual([p["name"] for p in packages], ["drift"])


@unittest.skipUnless(shutil.which("uv"), "uv not on PATH")
class UvFreshCloneTest(unittest.TestCase):
    def test_fresh_clone_syncs_and_runs_cli(self):
        # Simulate a fresh clone (tracked + non-ignored files only) and prove
        # a locked `uv sync` works and the CLI runs. --locked makes a missing
        # or stale uv.lock a failure instead of silently regenerating it.
        listing = _git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
        names = [n for n in listing.stdout.split("\0") if n and (REPO / n).is_file()]
        with tempfile.TemporaryDirectory() as tmp:
            clone = Path(tmp)
            for name in names:
                dest = clone / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / name, dest)
            sync = subprocess.run(["uv", "sync", "--locked"], cwd=clone,
                                  capture_output=True, text=True)
            self.assertEqual(sync.returncode, 0, sync.stderr)
            cli = subprocess.run(["uv", "run", "--locked", "python", "-m", "drift.cli", "--help"],
                                 cwd=clone, capture_output=True, text=True)
            self.assertEqual(cli.returncode, 0, cli.stderr)

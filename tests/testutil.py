"""
tests/testutil.py — shared scratch-DB fixture for drift tests.

Every DB-touching test gets its own temp project directory: paths.configure()
repoints every drift.paths.* constant at it, then db.init_db() builds a fresh
schema there. This must never touch the real ~/.drift install or a real
project's .drift/ data — see CLAUDE.md's "do NOT run install.sh" rule.

db_path is left as the default (None) throughout the suite rather than
":memory:": drift.db.get_db() routes ":memory:" through a process-wide
shared-cache connection (see db/__init__.py) that outlives any single test,
so two tests using ":memory:" in the same process would see each other's
rows. A real file under a fresh tempfile.mkdtemp() per test gives full
isolation with no extra bookkeeping.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from drift import paths
from drift.db import init_db


class DriftDBTestCase(unittest.TestCase):
    """Base test case: fresh scratch project directory + fresh schema per test."""

    def setUp(self) -> None:
        tmpdir = tempfile.mkdtemp(prefix="drift-test-")
        self.addCleanup(shutil.rmtree, tmpdir, ignore_errors=True)
        self.project_dir = Path(tmpdir).resolve()
        paths.configure(self.project_dir)
        init_db()

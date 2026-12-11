"""Acceptance tests for t-002: README.md documents the uv dev workflow."""
import re
import unittest
from pathlib import Path

README = (Path(__file__).resolve().parent.parent / "README.md").read_text()


class ReadmeDevSectionTest(unittest.TestCase):
    def test_dev_section_shows_sync_tests_and_server(self):
        # Contributors need all three uv commands in one dev section.
        m = re.search(r"^#{1,3} [^\n]*\b(Development|Developing|Dev)\b[^\n]*\n(.*?)(?=^#{1,3} |\Z)",
                      README, re.S | re.M | re.I)
        self.assertIsNotNone(m, "no Development section in README.md")
        body = m.group(2)
        self.assertIn("uv sync", body)
        self.assertIn("uv run python -m unittest discover -s tests -t .", body)
        self.assertRegex(body, r"uv run [^\n]*(drift|serve)")
        # g-002 owns the user install path: it must stay curl get.sh, no uv.
        install = re.search(r"^## Install\n(.*?)(?=^## )", README, re.S | re.M).group(1)
        self.assertIn("get.sh", install)
        self.assertNotIn("uv ", install)

"""Acceptance tests for t-008: docs use `drift serve --status`, not port 7842."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ServeStatusDocsTest(unittest.TestCase):
    def test_skill_health_check_uses_serve_status(self):
        # A hardcoded 7842 curl liveness check breaks once the server auto-picks
        # a port; the skill must ask `drift serve --status` instead.
        text = (ROOT / "drift.md").read_text()
        self.assertNotRegex(text, r"curl[^\n]*localhost:7842")
        self.assertIn("drift serve --status", text)

    def test_readme_dev_server_needs_no_home_override(self):
        # Per-project servers make the HOME override obsolete; the Development
        # section must not tell contributors to set it, and must point at
        # `drift serve --status` for finding the auto-picked port.
        text = (ROOT / "README.md").read_text()
        dev = text.split("\n## Development", 1)[1]
        dev = re.split(r"\n## ", dev, maxsplit=1)[0]
        self.assertNotIn("HOME=", dev)
        self.assertIn("drift serve --status", dev)


if __name__ == "__main__":
    unittest.main()

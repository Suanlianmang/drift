"""t-004: drift.md internals moved to README; UI Verification section dropped."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Distinctive tokens from each moved paragraph.
MOVED = [
    "--virtual-time-budget",
    ":not/:has/:is/:where",
    "setAttribute('data-drift'",
    "treated the same as no server at all",
]


class MoveInternals(unittest.TestCase):
    def setUp(self):
        self.drift_md = (ROOT / "drift.md").read_text()
        self.readme = (ROOT / "README.md").read_text()

    def test_internals_live_in_readme_not_drift_md(self):
        # Moved prose must land in README and leave drift.md, else the skill stays bloated.
        for token in MOVED:
            self.assertIn(token, self.readme, token)
            self.assertNotIn(token, self.drift_md, token)

    def test_ui_verification_section_gone(self):
        # The mandatory UI Verification section belongs in CLAUDE.md only.
        self.assertNotIn("UI Verification", self.drift_md)



if __name__ == "__main__":
    unittest.main()

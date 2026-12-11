"""t-005: drift.md tightened to 300-350 lines, repeats cut, protected text kept."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TightenDriftMd(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "drift.md").read_text()

    def test_length_and_summary_section(self):
        # Target size is the point of the task; the duplicate loop summary must be gone.
        n = len(self.text.splitlines())
        self.assertTrue(300 <= n <= 350, n)
        self.assertNotIn("Iteration loop (summary)", self.text)

    def test_test_cited_phrases_kept(self):
        # Phrases cited by other tests must survive trimming.
        self.assertIn("blocked until every checklist item is done or", self.text)
        self.assertIn("--scope role also accepts a bare role for --key", self.text)


if __name__ == "__main__":
    unittest.main()

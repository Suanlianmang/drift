"""
tests/test_lint_motion.py — g-014/t-023: lint flags raw motion values
in transition/animation declarations and docs describe the motion element.
Public entry: drift.analysis.lint.run_all (what `drift lint` runs).
"""

import unittest
from pathlib import Path

from drift.analysis.lint import run_all

_DRIFT_MD = Path(__file__).resolve().parent.parent / "drift.md"


def _page(css: str) -> str:
    return f"<style>.card {{ {css} }}</style><div class=\"card\">hi</div>"


def _issues(css: str) -> list:
    return run_all(_page(css), "a.html")


class MotionLintTests(unittest.TestCase):
    def test_raw_cubic_bezier_in_transition_or_animation_is_flagged(self):
        # Raw easing curves bypass the motion element; must be reported in every transition/animation form.
        for css in (
            "transition: opacity 0.3s cubic-bezier(0.4, 0, 0.2, 1);",
            "transition-timing-function: cubic-bezier(0.4, 0, 0.2, 1);",
            "animation-timing-function: cubic-bezier(0.4, 0, 0.2, 1);",
        ):
            with self.subTest(css=css):
                self.assertTrue(_issues(css), css)

    def test_raw_duration_in_transition_or_animation_is_flagged(self):
        # Raw ms/s durations bypass <name>-duration params; must be reported.
        for css in (
            "transition: opacity 200ms;",
            "transition-duration: 0.3s;",
            "animation: fade 1s;",
            "animation-duration: 150ms;",
        ):
            with self.subTest(css=css):
                self.assertTrue(_issues(css), css)

    def test_var_based_motion_and_unrelated_durations_pass(self):
        # var(--...) motion is the sanctioned form and durations outside transition/animation
        # are not motion; neither may be flagged. Guarded by a raw case so the test is not vacuous.
        self.assertTrue(_issues("transition: opacity 200ms;"))
        for css in (
            "transition: opacity var(--card-duration) var(--card-ease);",
            "animation: fade var(--card-duration) var(--card-ease);",
            "transition-duration: var(--card-duration);",
            "animation-delay: var(--card-delay);",
            "content: '200ms'; will-change: opacity;",
        ):
            with self.subTest(css=css):
                self.assertEqual([i for i in _issues(css) if "ms" in i.message or "cubic" in i.message
                                  or i.check.startswith("no-raw-motion") or "motion" in i.check], [], css)


class MotionDocsTests(unittest.TestCase):
    def test_drift_md_documents_motion_element(self):
        # Spec: drift.md must teach the motion element, naming, recording commands and the var() rule.
        text = _DRIFT_MD.read_text()
        for needle in (
            "motion",
            "<name>-ease",
            "<name>-duration",
            "drift elements add motion",
            "drift elements set",
            "drift elements approve --scope global",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertRegex(text, r"var\(--")

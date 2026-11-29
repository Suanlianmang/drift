"""
tests/test_main_js_capture_gate.py — cheap static assertion on
drift/ui/js/main.js (batch 2, item 4's UI half).

No JS test infra exists in this repo (no node/build step — see CLAUDE.md:
"native ES modules, hash router, no build step"), and this task explicitly
asks for a static check rather than adding JS tooling. This is NOT a
substitute for the CLAUDE.md-mandated UI verification (running the dev
server + a real browser screenshot) for drift/ui/js/ changes -- it only
locks in the textual shape of the fix so a future edit can't silently drop
the capture-mode gate without a source-level diff being visible here.

The bug this guards against: an open EventSource (SSE) counts as a pending
fetch to headless Chrome's virtual clock, so --virtual-time-budget never
elapses during a `drift screenshot --route` capture, and Chrome hangs until
killed at the 30s subprocess timeout. The fix is to skip connectSSE()
entirely when the page was loaded with ?capture=1.
"""

import re
import unittest
from pathlib import Path

_MAIN_JS = Path(__file__).resolve().parent.parent / "drift" / "ui" / "js" / "main.js"


class MainJsCaptureGateTests(unittest.TestCase):
    def setUp(self):
        self.source = _MAIN_JS.read_text(encoding="utf-8")

    def test_connect_sse_is_gated_on_the_capture_query_param(self):
        # Looks for the specific guard shape: an `if (!...has("capture"))`
        # (or equivalent single-quoted) immediately followed by a call to
        # connectSSE on the same line -- loose enough to survive minor
        # reformatting, tight enough that removing the gate (calling
        # connectSSE unconditionally again) fails this test.
        pattern = re.compile(
            r'if\s*\(\s*!.*\.has\(\s*[\'"]capture[\'"]\s*\)\s*\)\s*connectSSE\s*\(',
        )
        self.assertRegex(
            self.source, pattern,
            "main.js must gate connectSSE() behind the absence of a "
            "?capture query param, or route captures will hang Chrome "
            "until the subprocess timeout kills it.",
        )

    def test_capture_check_reads_from_location_search(self):
        # The gate must inspect the actual page URL (location.search), not
        # some other source -- otherwise ?capture=1 on the real request
        # would never be seen.
        self.assertIn("location.search", self.source)
        self.assertIn('URLSearchParams(location.search)', self.source)

    def test_an_unconditional_connect_sse_call_would_fail_this_suite(self):
        # Sanity-check the regex itself against the known-bad shape (what
        # the code looked like before this fix) so a change to the pattern
        # above can't accidentally make test_connect_sse_is_gated_on_the_
        # capture_query_param pass unconditionally.
        unconditional = "connectSSE(() => router.render());"
        pattern = re.compile(
            r'if\s*\(\s*!.*\.has\(\s*[\'"]capture[\'"]\s*\)\s*\)\s*connectSSE\s*\(',
        )
        self.assertNotRegex(unconditional, pattern)


if __name__ == "__main__":
    unittest.main()

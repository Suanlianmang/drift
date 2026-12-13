"""
tests/test_flow_links.py — a flow's arrows are the /screen/<id> links in its design files.

One real run of `drift --json context --type flow` in a scratch project whose
files link each other (a screen used twice, an onclick link, a commented-out
link, a link to the own screen, a link to a screen outside the flow), plus
pure checks of analysis.screen_links.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from drift.analysis.screen_links import ScreenLink, screen_links

REPO = Path(__file__).resolve().parent.parent

FILES = {
    "a.html": (
        '<a href="/screen/2" onclick="location=\'/screen/2\'">Next</a>'
        '<!-- <a href="/screen/3">old</a> -->'
        '<a href="/screen/1">Home</a>'
        '<a href="/screen/4">Help</a>'
    ),
    "b.html": (
        '<a href="/screen/1">Back</a><a href="/screen/1">Start</a>'
        "<button onclick=\"location.href='/screen/3'\">Go</button>"
    ),
    "c.html": "<p>The end</p>",
    "help.html": "<p>Help</p>",
}


class ScreenLinksPure(unittest.TestCase):
    def test_one_link_per_element(self):
        html = '<a href="/screen/3" onclick="go(\'/screen/3\')">Go</a>'
        self.assertEqual(screen_links(html), [ScreenLink(3, 1, "Go")])

    def test_comments_and_styles_are_not_links(self):
        html = '<!-- /screen/6 --><style>a{background:url(/screen/7)}</style><script>location="/screen/8"</script>'
        self.assertEqual(screen_links(html), [ScreenLink(8, 1, None)])

    def test_label_skips_style_text_and_falls_back_to_aria_label(self):
        html = '<a href="/screen/2"><style>.a{}</style> Go   on</a><a href="/screen/3" aria-label="Three"></a>'
        self.assertEqual(screen_links(html), [ScreenLink(2, 1, "Go on"), ScreenLink(3, 1, "Three")])


class FlowArrowsFromLinks(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)

    def drift(self, *args):
        res = subprocess.run([sys.executable, "-m", "drift.cli", *args], cwd=self.project, capture_output=True,
                             text=True, timeout=60, env={"PYTHONPATH": str(REPO), "PATH": "/usr/bin:/bin"})
        self.assertEqual(res.returncode, 0, f"drift {args} failed:\n{res.stdout}\n{res.stderr}")
        return res.stdout

    def test_context_lists_arrows_labels_and_off_flow_links(self):
        self.drift("init")
        for name, file in (("A", "a.html"), ("B", "b.html"), ("C", "c.html"), ("Help", "help.html")):
            (self.project / ".drift" / "design" / file).write_text(FILES[file])
            self.drift("screens", "add", "--name", name, "--file", file)
        self.drift("flows", "add", "--name", "Journey")
        for screen in (1, 2, 1, 3):  # A, B, A again, C: steps 1..4
            self.drift("flows", "add-step", "--id", "1", "--screen", str(screen))

        item = json.loads(self.drift("--json", "context", "--type", "flow", "--id", "1"))["item"]

        arrows = sorted((e["from_step"], e["to_step"], e["label"]) for e in item["edges"])
        self.assertEqual(arrows, [
            (1, 2, "Next"),         # one element with href and onclick is one link
            (2, 3, "Back ×2"),      # back to A: the nearest later step of A; two links, first text plus count
            (2, 4, None),           # an onclick button has no label
            (3, 2, "Next"),         # no later B step: the earliest; the own-screen link is no arrow
        ])
        self.assertEqual([(x["step_id"], x["screen_id"], x["name"]) for x in item["off_flow"]], [(1, 4, "Help"), (3, 4, "Help")])  # both A steps


if __name__ == "__main__":
    unittest.main()

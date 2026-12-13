"""
tests/test_component_use.py — temporarily swap a component variant into a screen with `?use=FILE` /
`--use FILE` (spec: drift/swap.py expand_uses, inline.resolve_components swaps, design_response).

Real `python -m drift.cli` subprocesses in a temp project (never ~/.drift or a real .drift/) and a real
`drift serve`. Chromium is used only by the screenshot / inspect test.

Fixture design files (all in .drift/design/):
  compose.html     component "Compose" variant 1, text COMPOSE_V1
  compose-v2.html  component "Compose" variant 2, text COMPOSE_V2
  shell.html       includes compose.html            (so the include is nested one level down)
  home.html        screen #1 "Home", includes shell.html  -> compose.html is reached at depth 2
  bare.html        screen #2 "Bare", includes no component
  style.css        non-HTML file
"""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CMD_TIMEOUT = 90
SERVER_TIMEOUT = 15


def _include(href):
    return f'<link rel="drift-component" href="{href}">'


FILES = {
    "compose.html": "<!DOCTYPE html><div>COMPOSE_V1</div>",
    "compose-v2.html": "<!DOCTYPE html><div>COMPOSE_V2</div>",
    "shell.html": f"<!DOCTYPE html><section>SHELL {_include('compose.html')}</section>",
    "home.html": f"<!DOCTYPE html><html><head></head><body><h1>HOME</h1>{_include('shell.html')}</body></html>",
    "bare.html": "<!DOCTYPE html><html><head></head><body><h1>BARE</h1></body></html>",
    "style.css": "body{margin:0}",
}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _env():
    return dict(os.environ, PYTHONPATH=str(REPO))


class UseBase(unittest.TestCase):
    """One scratch project per class; `serve` picks whether a real server runs for it."""

    serve = True

    @classmethod
    def setUpClass(cls):
        cls.project = Path(tempfile.mkdtemp())
        cls.server = None
        cls.base = None
        try:
            cls.drift_ok("init")
            cls.drift_ok("screen-type", "add", "phone", "375x667")
            design = cls.project / ".drift" / "design"
            for name, text in FILES.items():
                (design / name).write_text(text)
            # --force bypasses the "used in 2+ screens" guard; the include scan runs on add.
            cls.drift_ok("screens", "add", "--name", "Home", "--file", "home.html", "--screen-type", "phone")
            cls.drift_ok("screens", "add", "--name", "Bare", "--file", "bare.html", "--screen-type", "phone")
            cls.drift_ok("components", "add", "--name", "Compose", "--file", "compose.html", "--force")
            cls.drift_ok("add-variant", "--type", "component", "--id", "1", "--file", "compose-v2.html")
            cls.drift_ok("scan", "--force")
            if cls.serve:
                cls._start_server()
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        if cls.server is not None and cls.server.poll() is None:
            cls.run_drift("serve", "--stop")
            try:
                cls.server.wait(timeout=SERVER_TIMEOUT)
            except subprocess.TimeoutExpired:
                cls.server.kill()
                cls.server.wait(timeout=10)
        shutil.rmtree(cls.project, ignore_errors=True)

    @classmethod
    def run_drift(cls, *args):
        return subprocess.run([sys.executable, "-m", "drift.cli", *args], cwd=cls.project,
                              capture_output=True, text=True, timeout=CMD_TIMEOUT, env=_env())

    @classmethod
    def drift_ok(cls, *args):
        res = cls.run_drift(*args)
        assert res.returncode == 0, f"drift {args} failed:\n{res.stdout}\n{res.stderr}"
        return res.stdout

    @classmethod
    def _start_server(cls):
        cls.server = subprocess.Popen(
            [sys.executable, "-m", "drift.cli", "serve", "--port", str(_free_port())],
            cwd=cls.project, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_env())
        deadline = time.monotonic() + SERVER_TIMEOUT
        while time.monotonic() < deadline:
            assert cls.server.poll() is None, "server exited before it was running"
            res = cls.run_drift("--json", "serve", "--status")
            if res.stdout.strip() and json.loads(res.stdout).get("state") == "running":
                cls.base = f"http://127.0.0.1:{json.loads(res.stdout)['port']}"
                return
            time.sleep(0.2)
        raise AssertionError("server never reported state running")

    def get(self, path):
        """(status, body text) of a GET; HTTP errors return their status and body too."""
        try:
            with urllib.request.urlopen(self.base + path, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode()

    def tree_fingerprint(self):
        """Hash of every design file + the variants listing: a "nothing written" check at the source."""
        h = hashlib.sha256()
        for p in sorted((self.project / ".drift" / "design").iterdir()):
            h.update(p.name.encode() + p.read_bytes())
        h.update(self.drift_ok("--json", "tree").encode())
        return h.hexdigest()


class UseOverHttp(UseBase):
    def test_use_swaps_nested_include_and_writes_nothing(self):
        # Goal: happy path. Home reaches compose.html only through shell.html (depth 2), so a swap
        # applied just to the host's direct includes would leave COMPOSE_V1 in place. Also covers:
        # no ?use -> original page untouched (swap is opt-in); using the already-included variant is
        # a no-op, not an error; /screen/<id> honours ?use like /design/<file>; and the swap leaves
        # design files and the DB as they were (side-effect-free contract).
        before = self.tree_fingerprint()

        status, plain = self.get("/design/home.html")
        self.assertEqual(status, 200)
        self.assertIn("COMPOSE_V1", plain)
        self.assertNotIn("COMPOSE_V2", plain)

        status, swapped = self.get("/design/home.html?use=compose-v2.html")
        self.assertEqual(status, 200)
        self.assertIn("COMPOSE_V2", swapped)
        self.assertNotIn("COMPOSE_V1", swapped)
        self.assertIn("HOME", swapped)    # rest of the page intact
        self.assertIn("SHELL", swapped)   # the intermediate include is still rendered

        status, same = self.get("/design/home.html?use=compose.html")
        self.assertEqual(status, 200)
        self.assertIn("COMPOSE_V1", same)

        status, via_screen = self.get("/screen/1?use=compose-v2.html")
        self.assertEqual(status, 200)
        self.assertIn("COMPOSE_V2", via_screen)
        self.assertNotIn("COMPOSE_V1", via_screen)

        self.assertEqual(self.tree_fingerprint(), before)

    def test_invalid_use_is_http_400_with_spec_message(self):
        # Goal: every ValueError from expand_uses (and non-HTML + use) reaches the client as 400 with
        # {"error": msg}. A broken mapping would give 500, or 200 with the unswapped page. Each case
        # targets a different rule so one passing rule cannot mask another.
        cases = [
            ("/design/home.html?use=bare.html", "'bare.html' is not a component variant"),
            ("/design/home.html?use=compose.html&use=compose-v2.html",
             "variants of the same component"),
            ("/design/bare.html?use=compose-v2.html", "'bare.html' does not include component 'Compose'"),
            ("/screen/2?use=compose-v2.html", "does not include component 'Compose'"),
            ("/design/style.css?use=compose-v2.html", None),  # non-HTML: only status + JSON shape fixed
        ]
        for path, expected in cases:
            with self.subTest(path=path):
                status, body = self.get(path)
                self.assertEqual(status, 400, body)
                data = json.loads(body)
                self.assertEqual(set(data), {"error"})
                if expected:
                    self.assertIn(expected, data["error"])
        # The same-component message names both files.
        _, body = self.get("/design/home.html?use=compose.html&use=compose-v2.html")
        self.assertIn("'compose.html'", json.loads(body)["error"])
        self.assertIn("'compose-v2.html'", json.loads(body)["error"])


class UseCliNoServer(UseBase):
    serve = False

    def test_use_without_server_exits_1_before_any_capture(self):
        # Goal: swapping needs the server (file:// is unsupported), so both commands must fail up
        # front with the spec message, exit 1, and write no screenshot. Without the guard the CLI
        # would silently capture the unswapped file:// page and report success.
        shots = self.project / ".drift" / "screenshots"
        for cmd in ("screenshot", "inspect"):
            with self.subTest(cmd=cmd):
                res = self.run_drift(cmd, "--type", "screen", "--id", "1", "--use", "compose-v2.html")
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                self.assertIn("--use needs the drift server running ('drift serve').", res.stdout + res.stderr)
        self.assertEqual(list(shots.glob("*.png")), [] if shots.exists() else [])


class UseCliWithServer(UseBase):
    def test_screenshot_and_inspect_use_contract(self):
        # Goal: CLI contract with a live server. (a) screenshot --use writes variant_<id>+<stem>.png
        # and leaves the plain capture variant_<id>.png alone, --json data.use lists the files
        # ([] without --use); inspect reports the same list. (b) Bad input is rejected before Chromium
        # launches: non-variant file and --use with --route exit 1 and add no PNG.
        shots = self.project / ".drift" / "screenshots"

        plain = json.loads(self.drift_ok("--json", "screenshot", "--type", "screen", "--id", "1"))
        self.assertEqual(plain["use"], [])
        plain_path = Path(plain["path"])
        self.assertRegex(plain_path.name, r"^variant_\d+\.png$")
        plain_bytes = plain_path.read_bytes()
        vid = plain_path.stem.split("_")[1]

        swapped = json.loads(self.drift_ok("--json", "screenshot", "--type", "screen", "--id", "1",
                                           "--use", "compose-v2.html"))
        self.assertEqual(swapped["use"], ["compose-v2.html"])
        self.assertEqual(Path(swapped["path"]).name, f"variant_{vid}+compose-v2.png")
        self.assertTrue(Path(swapped["path"]).is_file())
        self.assertEqual(plain_path.read_bytes(), plain_bytes)  # never overwrites the plain capture

        inspected = json.loads(self.drift_ok("--json", "inspect", "--type", "screen", "--id", "1",
                                             "--use", "compose-v2.html"))
        self.assertEqual(inspected["use"], ["compose-v2.html"])

        before = sorted(p.name for p in shots.glob("*.png"))
        bad = (
            ("--use", "home.html"),                               # not a component variant
            ("--use", "compose-v2.html", "--route", "elements"),  # --use with --route
        )
        for extra in bad:
            with self.subTest(extra=extra):
                res = self.run_drift("screenshot", "--type", "screen", "--id", "1", *extra)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        res = self.run_drift("screenshot", "--type", "screen", "--id", "1", "--use", "home.html")
        self.assertIn("'home.html' is not a component variant", res.stdout + res.stderr)
        self.assertEqual(sorted(p.name for p in shots.glob("*.png")), before)


# ---------------------------------------------------------------------------
# Two-component fixtures: a host that includes components "Compose" AND "Other".
#   duo.html  screen #1 "Duo", includes compose.html and other.html (both at depth 1)
# ---------------------------------------------------------------------------

DUO_FILES = {
    "compose.html": "<!DOCTYPE html><div>COMPOSE_V1</div>",
    "compose-v2.html": "<!DOCTYPE html><div>COMPOSE_V2</div>",
    "other.html": "<!DOCTYPE html><div>OTHER_V1</div>",
    "other-v2.html": "<!DOCTYPE html><div>OTHER_V2</div>",
    "duo.html": ("<!DOCTYPE html><html><head></head><body><h1>DUO</h1>"
                 f"{_include('compose.html')}{_include('other.html')}</body></html>"),
}


class DuoBase(UseBase):
    """Project with components Compose (#1, v1+v2) and Other (#2, v1+v2), both included by screen Duo."""

    @classmethod
    def setUpClass(cls):
        cls.project = Path(tempfile.mkdtemp())
        cls.server = None
        cls.base = None
        cls._orig_root = None
        try:
            cls.drift_ok("init")
            cls.drift_ok("screen-type", "add", "phone", "375x667")
            design = cls.project / ".drift" / "design"
            for name, text in DUO_FILES.items():
                (design / name).write_text(text)
            cls.drift_ok("screens", "add", "--name", "Duo", "--file", "duo.html", "--screen-type", "phone")
            cls.drift_ok("components", "add", "--name", "Compose", "--file", "compose.html", "--force")
            cls.drift_ok("components", "add", "--name", "Other", "--file", "other.html", "--force")
            cls.drift_ok("add-variant", "--type", "component", "--id", "1", "--file", "compose-v2.html")
            cls.drift_ok("add-variant", "--type", "component", "--id", "2", "--file", "other-v2.html")
            cls.extra_setup()
            cls.drift_ok("scan", "--force")
            if cls.serve:
                cls._start_server()
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def extra_setup(cls):
        """Hook for subclasses that need more registrations before the scan."""

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "_orig_root", None) is not None:
            from drift import paths
            paths.configure(cls._orig_root)
        super().tearDownClass()

    @classmethod
    def point_paths_at_project(cls):
        """Aim the in-process drift.paths (and so the DB layer) at this scratch project."""
        from drift import paths
        if cls._orig_root is None:
            cls._orig_root = paths.DRIFT_DIR.parent
        paths.configure(cls.project)

    @property
    def design_dir(self):
        return self.project / ".drift" / "design"


class IncludeGuards(unittest.TestCase):
    """Pure-function checks of drift.server.inline: no DB, no server."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.design = self.tmp / "design"
        self.design.mkdir()

    def test_include_cycle_terminates(self):
        # Goal: a.html includes b.html includes a.html. The depth cap (10) must end both the render and
        # the include scan. Without the cap resolve_components recurses forever (RecursionError) and
        # included_files never returns. included_files must also report both files, so an empty-set
        # shortcut cannot pass.
        from drift.server.inline import included_files, resolve_components
        a = f"<!DOCTYPE html><p>A_TEXT</p>{_include('b.html')}"
        b = f"<!DOCTYPE html><p>B_TEXT</p>{_include('a.html')}"
        (self.design / "a.html").write_text(a)
        (self.design / "b.html").write_text(b)

        rendered = resolve_components(a, self.design, {})
        self.assertIn("A_TEXT", rendered)
        self.assertIn("B_TEXT", rendered)

        self.assertEqual(included_files(a, self.design), {"a.html", "b.html"})

    def test_include_escaping_design_dir_is_not_read(self):
        # Goal: href "../secret.html" points at a real file OUTSIDE design_dir. It must be treated as
        # missing: the marker never reaches the render, the not-found comment appears, and
        # included_files does not list it. A legit include in the same page must still resolve, so the
        # guard cannot pass by rejecting everything.
        from drift.server.inline import included_files, resolve_components
        (self.tmp / "secret.html").write_text("<div>SECRET_MARKER</div>")
        (self.design / "ok.html").write_text("<div>OK_MARKER</div>")
        html = f"<!DOCTYPE html><body>{_include('../secret.html')}{_include('ok.html')}</body>"

        rendered = resolve_components(html, self.design, {})
        self.assertNotIn("SECRET_MARKER", rendered)
        self.assertIn("drift-component not found", rendered)
        self.assertIn("OK_MARKER", rendered)

        found = included_files(html, self.design)
        self.assertIn("ok.html", found)
        self.assertFalse([f for f in found if "secret" in f], found)


class WrapperVariantUnit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.design = self.tmp / "design"
        self.design.mkdir()

    def test_wrapper_variant_that_includes_the_swapped_file_renders_each_once(self):
        # Goal: variant wrap.html itself includes compose.html (the file being swapped away). The swap
        # must apply to the host's include only; the include INSIDE the substituted variant resolves
        # to the real compose.html. Buggy: the swap re-applies inside wrap.html, so wrap.html includes
        # itself until the depth cap (WRAP many times, COMPOSE_V1 never, or raw links left over).
        from drift.server.inline import resolve_components
        (self.design / "compose.html").write_text("<div>COMPOSE_V1</div>")
        (self.design / "wrap.html").write_text(f"<section>WRAP{_include('compose.html')}</section>")
        host = f"<!DOCTYPE html><body>{_include('compose.html')}</body>"

        rendered = resolve_components(host, self.design, {"compose.html": "wrap.html"})
        self.assertEqual(rendered.count("WRAP"), 1, rendered)
        self.assertEqual(rendered.count("COMPOSE_V1"), 1, rendered)
        self.assertNotIn('rel="drift-component"', rendered)


class DuoExpandUses(DuoBase):
    serve = False

    def test_two_different_components_swap_together(self):
        # Goal: --use X --use Y where X and Y are variants of two DIFFERENT components that the host
        # includes. expand_uses must return one swap per component (keyed by the file the host currently
        # includes), and resolve_components must apply both. A bug that keeps only the last (or first)
        # use, or rejects different components as "same component", leaves one V1 in the render.
        from drift.server.inline import resolve_components
        from drift.swap import expand_uses
        self.point_paths_at_project()

        swaps = expand_uses(["compose-v2.html", "other-v2.html"], "duo.html", self.design_dir)
        self.assertEqual(swaps, {"compose.html": "compose-v2.html", "other.html": "other-v2.html"})

        host_html = (self.design_dir / "duo.html").read_text()
        rendered = resolve_components(host_html, self.design_dir, swaps)
        self.assertIn("COMPOSE_V2", rendered)
        self.assertIn("OTHER_V2", rendered)
        self.assertNotIn("COMPOSE_V1", rendered)
        self.assertNotIn("OTHER_V1", rendered)


class DuoScreenshotName(DuoBase):
    def test_screenshot_with_two_uses_names_file_order_independently(self):
        # Goal: the PNG name encodes every --use token, SORTED, so the same set of swaps always maps to
        # one file: variant_<id>+<tokenA>+<tokenB>.png whichever order the flags came in. A name that
        # follows command-line order would write two files for one render; dropping a token or a
        # missing sort fails the second order.
        plain = json.loads(self.drift_ok("--json", "screenshot", "--type", "screen", "--id", "1"))
        vid = Path(plain["path"]).stem.split("_")[1]

        for first, second in (("compose-v2", "other-v2"), ("other-v2", "compose-v2")):
            with self.subTest(order=(first, second)):
                out = json.loads(self.drift_ok(
                    "--json", "screenshot", "--type", "screen", "--id", "1",
                    "--use", f"{first}.html", "--use", f"{second}.html"))
                self.assertEqual(Path(out["path"]).name, f"variant_{vid}+compose-v2+other-v2.png")
                self.assertTrue(Path(out["path"]).is_file())


class AmbiguousVariantFile(DuoBase):
    @classmethod
    def extra_setup(cls):
        # compose.html is now a variant of BOTH component 1 (Compose) and component 2 (Other).
        cls.drift_ok("add-variant", "--type", "component", "--id", "2", "--file", "compose.html")

    def test_file_registered_under_two_components_is_rejected(self):
        # Goal: a file that belongs to two components cannot say which component it swaps, so it is
        # "is a variant of more than one component" for --use purposes, both in expand_uses (ValueError) and over HTTP
        # (400 with the same message). Picking one component silently would swap the wrong thing.
        from drift.swap import expand_uses
        self.point_paths_at_project()

        with self.assertRaises(ValueError) as ctx:
            expand_uses(["compose.html"], "duo.html", self.design_dir)
        self.assertIn("is a variant of more than one component", str(ctx.exception))

        status, body = self.get("/design/duo.html?use=compose.html")
        self.assertEqual(status, 400, body)
        self.assertIn("is a variant of more than one component", json.loads(body)["error"])


# ---------------------------------------------------------------------------
# Screen with two screen types where only the NON-selected variant includes the component.
#   a.html  screen #1 "Multi", phone variant, selected, no include
#   b.html  same screen, tablet variant, includes compose.html
#   wrap.html  component Compose variant 3: WRAP + include of compose.html
# ---------------------------------------------------------------------------

class UnselectedHost(UseBase):
    @classmethod
    def setUpClass(cls):
        cls.project = Path(tempfile.mkdtemp())
        cls.server = None
        cls.base = None
        try:
            cls.drift_ok("init")
            cls.drift_ok("screen-type", "add", "phone", "375x667")
            cls.drift_ok("screen-type", "add", "tablet", "768x1024")
            design = cls.project / ".drift" / "design"
            files = {
                "compose.html": "<!DOCTYPE html><div>COMPOSE_V1</div>",
                "compose-v2.html": "<!DOCTYPE html><div>COMPOSE_V2</div>",
                "wrap.html": f"<section>WRAP{_include('compose.html')}</section>",
                "a.html": "<!DOCTYPE html><html><body><h1>A</h1></body></html>",
                "b.html": f"<!DOCTYPE html><html><body><h1>B</h1>{_include('compose.html')}</body></html>",
            }
            for name, text in files.items():
                (design / name).write_text(text)
            cls.drift_ok("screens", "add", "--name", "Multi", "--file", "a.html", "--screen-type", "phone")
            cls.drift_ok("add-variant", "--type", "screen", "--id", "1", "--file", "b.html",
                         "--screen-type", "tablet")
            cls.drift_ok("components", "add", "--name", "Compose", "--file", "compose.html", "--force")
            cls.drift_ok("add-variant", "--type", "component", "--id", "1", "--file", "compose-v2.html")
            cls.drift_ok("add-variant", "--type", "component", "--id", "1", "--file", "wrap.html")
            cls.drift_ok("scan", "--force")
            cls._start_server()
        except BaseException:
            cls.tearDownClass()
            raise

    def test_wrapper_variant_over_http_renders_each_once(self):
        # Goal: HTTP side of the wrapper-variant bug (see WrapperVariantUnit): ?use=wrap.html on a host
        # that includes compose.html shows WRAP once, COMPOSE_V1 once, and no raw include link.
        status, body = self.get("/design/b.html?use=wrap.html")
        self.assertEqual(status, 200, body)
        self.assertEqual(body.count("WRAP"), 1, body)
        self.assertEqual(body.count("COMPOSE_V1"), 1, body)
        self.assertNotIn('rel="drift-component"', body)

    def test_blank_use_is_400_over_http_and_clean_cli_error(self):
        # Goal: `?use=` / `--use ""` is just another non-variant file: HTTP 400 {"error"} naming
        # "is not a component variant" (not a 500), and the CLI exits 1 with no traceback and no PNG.
        status, body = self.get("/design/b.html?use=")
        self.assertEqual(status, 400, body)
        data = json.loads(body)
        self.assertEqual(set(data), {"error"})
        self.assertIn("is not a component variant", data["error"])

        res = self.run_drift("screenshot", "--type", "screen", "--id", "1", "--use", "")
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 1, out)
        self.assertNotIn("Traceback", out)
        shots = self.project / ".drift" / "screenshots"
        self.assertEqual(list(shots.glob("*.png")) if shots.exists() else [], [])

    def test_used_in_files_lists_unselected_host_file_and_it_accepts_use(self):
        # Goal: Compose's used_in row for screen Multi must name the file that actually includes it.
        # Selected file a.html does not; b.html (non-selected variant) does, so files == ["b.html"].
        # A Try-in link built from the selected file would point at a.html and 400 on ?use. Then
        # /design/<files[0]>?use=compose-v2.html must render 200 with COMPOSE_V2.
        status, body = self.get("/api/components/1")
        self.assertEqual(status, 200, body)
        rows = json.loads(body)["used_in"]
        self.assertEqual([r["id"] for r in rows], [1])
        self.assertEqual(rows[0]["files"], ["b.html"])

        status, page = self.get(f"/design/{rows[0]['files'][0]}?use=compose-v2.html")
        self.assertEqual(status, 200, page)
        self.assertIn("COMPOSE_V2", page)
        self.assertNotIn("COMPOSE_V1", page)


if __name__ == "__main__":
    unittest.main()

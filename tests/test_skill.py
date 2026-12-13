"""
tests/test_skill.py — the packaged /drift skill and `drift skill install`.

Covers the installer (real `python -m drift.cli skill install` subprocesses),
default location resolution (drift.skill_install.default_skill_dirs) and the
shape contract of the packaged skill files under drift/skill/.

Isolation: every install passes --dest under a temp dir, and every subprocess
gets HOME and CLAUDE_CONFIG_DIR pointed at temp dirs, so the real ~/.claude,
~/.claude-nt and ~/.drift are never touched.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from importlib import resources
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CMD_TIMEOUT = 60
LEGACY_HEADER = "# /drift — Design Exploration Session"
REFERENCES = ("cli", "elements", "composition", "board")


class InstallCli(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = self.tmp / "cfg"  # stands in for ~/.claude
        self.home = self.tmp / "home"
        self.cwd = self.tmp / "cwd"
        for d in (self.cfg, self.home, self.cwd):
            d.mkdir()
        self.dest = self.cfg / "skills" / "drift"
        self.legacy = self.cfg / "commands" / "drift.md"

    def drift(self, *args, ok=(0,)):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["HOME"] = str(self.home)
        env["CLAUDE_CONFIG_DIR"] = str(self.cfg)
        res = subprocess.run(
            [sys.executable, "-m", "drift.cli", *args],
            cwd=self.cwd, capture_output=True, text=True, timeout=CMD_TIMEOUT, env=env,
        )
        self.assertIn(res.returncode, ok, f"drift {args} failed:\n{res.stdout}\n{res.stderr}")
        return res

    def test_install_replaces_legacy_command_and_rerun_overwrites_cleanly(self):
        # Happy path + side-effect contract: first install lays down SKILL.md, the four
        # references and .drift-version, and deletes the old drift-owned slash command.
        # Re-install over a drift-owned dest must drop stale files (atomic replace),
        # not merge into the old tree.
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text(LEGACY_HEADER + "\nold body\n")

        res = self.drift("skill", "install", "--dest", str(self.dest))
        self.assertIn("drift skill v", res.stdout)
        self.assertIn(f"installed at {self.dest}", res.stdout)
        self.assertIn("Start a new Claude Code session to load it.", res.stdout)
        self.assertTrue((self.dest / "SKILL.md").is_file())
        for name in REFERENCES:
            self.assertTrue((self.dest / "references" / f"{name}.md").is_file(), name)
        version = (self.dest / ".drift-version").read_text().strip()
        self.assertTrue(version)
        self.assertFalse(self.legacy.exists(), "drift-owned legacy command must be removed")

        # Stale file from an older install must vanish on re-install.
        (self.dest / "stale.md").write_text("old")
        out = json.loads(self.drift("--json", "skill", "install", "--dest", str(self.dest)).stdout)
        self.assertFalse((self.dest / "stale.md").exists())
        self.assertTrue((self.dest / "SKILL.md").is_file())
        self.assertEqual(out["path"], str(self.dest))
        self.assertEqual(out["version"], version)
        self.assertIsNone(out["legacy_removed"])  # already gone from run 1
        self.assertIsNone(out["legacy_kept"])
        # No temp dirs left beside dest.
        self.assertEqual([p.name for p in self.dest.parent.iterdir()], ["drift"])

    def test_foreign_dest_refused_without_force_and_installed_with_force(self):
        # Safety: a dest without .drift-version is not ours (user's own skill). Must exit 1,
        # mention --force and leave the user's file intact; --force then installs.
        self.dest.mkdir(parents=True)
        mine = self.dest / "mine.md"
        mine.write_text("user content")

        res = self.drift("skill", "install", "--dest", str(self.dest), ok=(1,))
        self.assertIn("--force", res.stdout + res.stderr)
        self.assertEqual(mine.read_text(), "user content")
        self.assertFalse((self.dest / ".drift-version").exists())
        self.assertFalse((self.dest / "SKILL.md").exists())

        self.drift("skill", "install", "--dest", str(self.dest), "--force")
        self.assertTrue((self.dest / "SKILL.md").is_file())
        self.assertTrue((self.dest / ".drift-version").is_file())

    def test_install_without_dest_uses_claude_config_dir_not_home(self):
        # Default-location contract: with no --dest, CLAUDE_CONFIG_DIR (not ~/.claude) is
        # the base. Installs to <cfg>/skills/drift, removes the drift-owned legacy
        # <cfg>/commands/drift.md, reports that path in --json, and creates nothing under
        # <home>/.claude. A bug that ignored CLAUDE_CONFIG_DIR would write to home.
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text(LEGACY_HEADER + "\nold body\n")

        out = json.loads(self.drift("--json", "skill", "install").stdout)

        self.assertEqual(out["path"], str(self.dest))
        self.assertTrue((self.dest / "SKILL.md").is_file())
        self.assertTrue((self.dest / ".drift-version").is_file())
        self.assertFalse(self.legacy.exists(), "drift-owned legacy command must be removed")
        self.assertFalse((self.home / ".claude").exists(), "must not fall back to ~/.claude")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores chmod")
    def test_failed_install_exits_1_cleanly_and_leaves_no_residue(self):
        # Error path + atomicity: dest's parent is read-only, so the temp-dir copy fails
        # mid-install. Must exit 1 with a readable message (no traceback), and leave no
        # dest and no leftover temp dir in the parent (no partial state).
        skills = self.cfg / "skills"
        skills.mkdir()
        before = sorted(p.name for p in skills.iterdir())
        skills.chmod(0o500)
        self.addCleanup(skills.chmod, 0o700)  # so rmtree cleanup can delete it

        res = self.drift("skill", "install", "--dest", str(self.dest), ok=(1,))

        combined = res.stdout + res.stderr
        self.assertTrue(combined.strip(), "an error message is expected")
        self.assertNotIn("Traceback", combined)
        self.assertFalse(self.dest.exists())
        self.assertEqual(sorted(p.name for p in skills.iterdir()), before)


class DefaultDirsAndLegacy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_default_dirs_and_foreign_legacy_kept(self):
        # Location resolution + legacy safety. CLAUDE_CONFIG_DIR wins when set and non-empty; unset or empty falls back to ~/.claude.
        from drift.skill_install import default_skill_dirs

        cfg, home = self.tmp / "cfg", self.tmp / "home"
        self.assertEqual(
            default_skill_dirs({"CLAUDE_CONFIG_DIR": str(cfg)}, home),
            (cfg / "skills" / "drift", cfg / "commands" / "drift.md"),
        )
        fallback = (home / ".claude" / "skills" / "drift", home / ".claude" / "commands" / "drift.md")
        self.assertEqual(default_skill_dirs({}, home), fallback)
        self.assertEqual(default_skill_dirs({"CLAUDE_CONFIG_DIR": ""}, home), fallback)

        # A commands/drift.md the user wrote themselves (different first line) must survive
        # install and be reported as legacy_kept, never deleted.
        from drift.skill_install import install_skill

        dest = self.tmp / "skills" / "drift"
        legacy = self.tmp / "commands" / "drift.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("# my own drift command\n")

        result = install_skill(resources.files("drift") / "skill", dest, legacy, "9.9.9")
        self.assertEqual(result.legacy_kept, legacy)
        self.assertIsNone(result.legacy_removed)
        self.assertEqual(legacy.read_text(), "# my own drift command\n")
        self.assertEqual((dest / ".drift-version").read_text().strip(), "9.9.9")


class PackagedContent(unittest.TestCase):
    def test_skill_md_contract(self):
        # The packaged skill must be loadable by Claude Code: frontmatter name/description,
        # description <= 1024 chars, short body, and SKILL.md <-> references/ in lockstep
        # (no unindexed reference, no index entry for a missing file).
        root = resources.files("drift") / "skill"
        text = (root / "SKILL.md").read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[0].strip(), "---")
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        front = {}
        for line in lines[1:end]:
            if ":" in line and not line.startswith((" ", "\t")):
                key, _, value = line.partition(":")
                front[key.strip()] = value.strip()
        body = lines[end + 1:]

        self.assertEqual(front.get("name"), "drift")
        description = front.get("description", "")
        self.assertTrue(description)
        self.assertLessEqual(len(description), 1024)
        self.assertLessEqual(len(body), 150)

        ref_dir = root / "references"
        on_disk = {p.name for p in ref_dir.iterdir() if p.name.endswith(".md")}
        self.assertEqual(on_disk, {f"{n}.md" for n in REFERENCES})
        named = set(re.findall(r"references/([\w.-]+\.md)", "\n".join(body)))
        self.assertEqual(named, on_disk)


if __name__ == "__main__":
    unittest.main()

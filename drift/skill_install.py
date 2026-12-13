"""
skill_install.py — copy the packaged /drift skill into a Claude Code skills directory.

Paths are injected; nothing here reads the environment or the home directory
except through default_skill_dirs' arguments.
"""

import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path

VERSION_FILE = ".drift-version"
LEGACY_FIRST_LINE = "# /drift — Design Exploration Session"


@dataclass(frozen=True)
class SkillInstall:
    path: Path
    version: str
    legacy_removed: Path | None
    legacy_kept: Path | None


def default_skill_dirs(env: Mapping[str, str], home: Path) -> tuple[Path, Path]:
    """(skill dir, legacy slash-command file) under CLAUDE_CONFIG_DIR, else ~/.claude."""
    configured = env.get("CLAUDE_CONFIG_DIR")
    base = Path(configured) if configured else home / ".claude"
    return base / "skills" / "drift", base / "commands" / "drift.md"


def install_skill(source: Traversable, dest: Path, legacy: Path, version: str, force: bool = False) -> SkillInstall:
    """Replace `dest` with a copy of `source` stamped with `version`; drop the old drift-written command file."""
    assert version, "version must not be empty"
    if dest.exists() and not (dest / VERSION_FILE).is_file() and not force:
        raise ValueError(f"{dest} exists and was not written by drift; pass --force to replace it.")

    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".drift-skill-", dir=dest.parent))
    try:
        _copy_tree(source, staging)
        (staging / VERSION_FILE).write_text(version + "\n", encoding="utf-8")
        if dest.is_dir():
            shutil.rmtree(dest)
        elif dest.exists():
            dest.unlink()
        staging.rename(dest)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    removed, kept = _handle_legacy(legacy)
    return SkillInstall(path=dest, version=version, legacy_removed=removed, legacy_kept=kept)


def _copy_tree(source: Traversable, target: Path) -> None:
    """Copy a resource tree iteratively (no recursion); depth and size are bounded by the package."""
    pending = [(source, target)]
    for _ in range(10_000):
        if not pending:
            return
        node, destination = pending.pop()
        for child in node.iterdir():
            if child.name == "__pycache__":
                continue
            if child.is_dir():
                (destination / child.name).mkdir()
                pending.append((child, destination / child.name))
            else:
                (destination / child.name).write_bytes(child.read_bytes())
    raise ValueError("skill source tree too large")


def _handle_legacy(legacy: Path) -> tuple[Path | None, Path | None]:
    if not legacy.is_file():
        return None, None
    with legacy.open(encoding="utf-8", errors="replace") as handle:
        first_line = handle.readline().rstrip("\r\n")
    if first_line == LEGACY_FIRST_LINE:
        legacy.unlink()
        return legacy, None
    return None, legacy

"""cli/cmd_skill.py — `drift skill install`: copy the packaged /drift skill into Claude Code's skills directory."""

import os
from importlib import metadata, resources
from pathlib import Path

import typer

from drift.cli.common import command, error, group, lines
from drift.skill_install import default_skill_dirs, install_skill

app = group("skill", "Packaged /drift skill commands")


@command(app, "install", help="Install the /drift skill matching this drift version")
def install(
    dest: Path = typer.Option(None, "--dest", help="Skill directory (default: ${CLAUDE_CONFIG_DIR:-~/.claude}/skills/drift)"),
    force: bool = typer.Option(False, "--force", help="Replace a destination drift did not write"),
) -> dict:
    if dest is None:
        dest, legacy = default_skill_dirs(os.environ, Path.home())
    else:
        legacy = dest.parent.parent / "commands" / "drift.md"
    version = metadata.version("drift")
    try:
        result = install_skill(resources.files("drift") / "skill", dest, legacy, version, force=force)
    except (ValueError, OSError) as exc:
        return error(str(exc))

    output = [f"drift skill v{result.version} installed at {result.path}. Start a new Claude Code session to load it."]
    if result.legacy_kept is not None:
        output.append(f"Warning: kept {result.legacy_kept} (not written by drift); remove it if /drift loads the old instructions.")
    data = {
        "path": str(result.path),
        "version": result.version,
        "legacy_removed": str(result.legacy_removed) if result.legacy_removed else None,
        "legacy_kept": str(result.legacy_kept) if result.legacy_kept else None,
    }
    return lines(output, data)

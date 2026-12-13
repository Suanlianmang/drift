"""
cli/__init__.py — drift CLI entry point (Typer).

Command functions return result dicts; cli/render.py is the only place
that prints. See cli/common.py for the shared command wrapper.
"""

import json as json_module
import sys

import typer

from drift.cli import cmd_elements, cmd_notes, cmd_quality, cmd_screen_types, cmd_skill, cmd_top  # noqa: F401  (register root commands)
from drift.cli.cmd_entities import entity_app
from drift.cli.common import ENTITY_TYPES, json_enabled, package_version, root, set_json, upgrade_line  # noqa: F401  (upgrade_line: server/app.py)

for _entity_type in ENTITY_TYPES:
    root.add_typer(entity_app(_entity_type))
root.add_typer(cmd_elements.app)
root.add_typer(cmd_notes.app)
root.add_typer(cmd_screen_types.app)
root.add_typer(cmd_skill.app)


def _options_json(value: bool) -> bool:
    # Eager so `drift --json --version` sees the flag: eager options run in command-line order.
    set_json(value)
    return value


def _options_version(value: bool) -> None:
    if not value:
        return
    version = package_version()
    if json_enabled():
        typer.echo(json_module.dumps({"version": version}))
    else:
        typer.echo(f"drift {version}")
    raise typer.Exit(0)


@root.callback()
def _options(
    json: bool = typer.Option(False, "--json", is_eager=True, callback=_options_json, help="Emit machine-readable JSON instead of text"),
    version: bool = typer.Option(False, "--version", is_eager=True, callback=_options_version, help="Print the drift version and exit"),
) -> None:
    set_json(json)


def cli_main() -> None:
    """Console-script entry point."""
    if sys.flags.optimize:
        sys.stderr.write("drift refuses to run under python -O: input checks use assert, which -O removes. Run without -O.\n")
        sys.exit(1)
    root(prog_name="drift")

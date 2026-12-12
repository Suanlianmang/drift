"""
cli/__init__.py — drift CLI entry point.

main(argv, out) — no bare sys.argv / print anywhere in command functions.
Command functions return result dicts; cli/render.py is the only place
that writes to `out`.
"""

import argparse
import sys

from drift import paths
from drift.cli import render
from drift.db import migrate
from drift.cli.cmd_entities import build_entity_subparser, dispatch_entity
from drift.cli.cmd_top import build_top_parsers, dispatch_top
from drift.cli.cmd_elements import build_elements_subparser, dispatch_elements
from drift.cli.cmd_quality import build_quality_parsers, dispatch_quality
from drift.cli.cmd_colors import build_colors_subparser, dispatch_colors
from drift.cli.cmd_screen_types import build_screen_types_subparser, dispatch_screen_types
from drift.cli.cmd_checklist import build_checklist_subparser, dispatch_checklist


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="drift", description="drift design exploration tracker CLI")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON instead of text")
    sub = parser.add_subparsers(dest="group", required=True)

    build_entity_subparser(sub, "screens", "screen")
    build_entity_subparser(sub, "components", "component")
    build_entity_subparser(sub, "flows", "flow")
    build_top_parsers(sub)
    build_elements_subparser(sub)
    build_quality_parsers(sub)
    build_colors_subparser(sub)
    build_screen_types_subparser(sub)
    build_checklist_subparser(sub)

    return parser


_ENTITY_GROUPS = {"screens": "screen", "components": "component", "flows": "flow"}


def upgrade_line(up: migrate.UpgradeResult) -> str:
    return f"Upgraded .drift/design.db v{up.old_version} → v{up.new_version} (backup: {up.backup.name})."


def main(argv: list[str], out) -> int:
    """Parse argv, dispatch, render the result to `out`. Returns process exit code."""
    assert isinstance(argv, list), f"argv must be a list: {type(argv)!r}"

    parser = _build_parser()
    args = parser.parse_args(argv)
    paths.configure(__import__("pathlib").Path.cwd())

    upgraded = None
    try:
        upgraded = migrate.upgrade(paths.DB_PATH) if paths.DB_PATH.exists() else None
        if args.group in _ENTITY_GROUPS:
            result = dispatch_entity(_ENTITY_GROUPS[args.group], args)
        elif args.group == "elements":
            result = dispatch_elements(args)
        elif args.group in {"rules", "audit", "lint", "check", "suggestions", "scan", "link-impl"}:
            result = dispatch_quality(args)
        elif args.group == "colors":
            result = dispatch_colors(args)
        elif args.group == "screen-type":
            result = dispatch_screen_types(args)
        elif args.group == "checklist":
            result = dispatch_checklist(args)
        else:
            result = dispatch_top(args)
    except migrate.SchemaError as exc:
        result = {"kind": "error", "text": str(exc), "data": {"error": str(exc)}}
        upgraded = None
    except FileNotFoundError as exc:
        result = {"kind": "error", "text": f"{exc} — run 'drift init' first.", "data": {"error": str(exc)}}
    except ValueError as exc:
        result = {"kind": "error", "text": str(exc), "data": {"error": str(exc)}}
    except AssertionError as exc:
        result = {"kind": "error", "text": str(exc), "data": {"error": str(exc)}}

    if upgraded is not None:
        result["upgrade_line"] = upgrade_line(upgraded)
        if isinstance(result.get("data"), dict):
            result["data"]["schema_upgrade"] = {
                "from": upgraded.old_version, "to": upgraded.new_version, "backup": str(upgraded.backup),
            }

    render.render(result, json_mode=args.json, out=out)
    return 1 if result.get("kind") == "error" else 0


def _optimize_refusal(level: int) -> str | None:
    if level == 0:
        return None
    return "drift refuses to run under python -O: input checks use assert, which -O removes. Run without -O."


def cli_main() -> None:
    """Console-script entry point."""
    refusal = _optimize_refusal(sys.flags.optimize)
    if refusal:
        sys.stderr.write(refusal + "\n")
        sys.exit(1)
    sys.exit(main(sys.argv[1:], sys.stdout))

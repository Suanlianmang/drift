"""
cli/common.py — what every command shares: the result-command decorator
(paths, schema upgrade, error mapping, render, exit code), the global
--json flag, and option types.

A command function returns a result dict {"kind", "data", ...}; render.py
is the only place output is printed.
"""

import functools
import shutil
import sqlite3
from importlib import metadata
from pathlib import Path
from typing import Callable, Literal, get_args

import typer

from drift import ids, paths
from drift.cli import render
from drift.db import migrate

EntityType = Literal["screen", "component", "flow"]
ENTITY_TYPES = get_args(EntityType)
# Types with variants (design files); a flow is a graph of screens and has none.
VariantType = Literal["screen", "component"]

_state = {"json": False}


def set_json(value: bool) -> None:
    _state["json"] = value


def json_enabled() -> bool:
    return _state["json"]


def package_version() -> str:
    """Installed drift version; the single source for --version and the skill installer."""
    return metadata.version("drift")


def emit(result: dict) -> None:
    """Render a result now, mid-command (e.g. before a long-running server blocks)."""
    render.render(result, json_mode=_state["json"])


def upgrade_line(up: migrate.UpgradeResult) -> str:
    return f"Upgraded .drift/design.db v{up.old_version} → v{up.new_version} (backup: {up.backup.name})."


def place_design_file(file_arg: str) -> tuple[str, list[str]]:
    """Resolve a variant --file into a name inside .drift/design/. Returns (stored name, output lines).

    An absolute path or a path with a directory is copied in (renamed on a name clash).
    A bare name is taken as already living in design/ and only warned about when missing.
    Raises ValueError when a path to copy does not exist.
    """
    src = Path(file_arg)
    if not (src.is_absolute() or src.parent != Path(".")):
        if (paths.DESIGN_DIR / file_arg).exists():
            return file_arg, []
        return file_arg, ["Warning: file not found in .drift/design/ — the server will 404. Copy the file there first."]
    if not src.exists():
        raise ValueError(f"file not found: {src}")
    destination = paths.DESIGN_DIR / src.name
    if destination.exists() and destination.resolve() != src.resolve():
        destination = paths.DESIGN_DIR / f"{src.stem}-{ids.suffix()}{src.suffix}"
    if not destination.exists():
        paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, destination)
    return destination.name, [f"Copied {destination.name} into .drift/design/"]


def error(text: str, **extra) -> dict:
    """An error result; "Error: " is prefixed unless the text already says it."""
    if not text.startswith(("Error:", "Warning:")):
        text = f"Error: {text}"
    return {"kind": "error", "text": text, "data": {"error": text, **extra}}


def message(text: str, data) -> dict:
    return {"kind": "message", "text": text, "data": data}


def lines(lines: list[str], data) -> dict:
    return {"kind": "lines", "lines": lines, "data": data}


def _run(fn: Callable[..., dict], *args, **kwargs) -> None:
    paths.configure(Path.cwd())
    upgraded = None
    try:
        upgraded = migrate.upgrade(paths.DB_PATH) if paths.DB_PATH.exists() else None
        result = fn(*args, **kwargs)
    except migrate.SchemaError as exc:
        result, upgraded = error(str(exc)), None
    except FileNotFoundError as exc:
        result = error(f"{exc} — run 'drift init' first.")
    except (ValueError, AssertionError) as exc:
        result = error(str(exc))
    except sqlite3.IntegrityError as exc:
        result = error(f"a referenced item does not exist ({exc}).")
    except sqlite3.OperationalError:
        if paths.DB_PATH.exists():
            raise
        result = error("no drift project here — run 'drift init' first.")

    if upgraded is not None:
        result["upgrade_line"] = upgrade_line(upgraded)
        if isinstance(result.get("data"), dict):
            result["data"]["schema_upgrade"] = {
                "from": upgraded.old_version, "to": upgraded.new_version, "backup": str(upgraded.backup),
            }

    render.render(result, json_mode=_state["json"])
    if result.get("kind") == "error":
        raise typer.Exit(1)


def command(app: typer.Typer, name: str | None = None, **kwargs):
    """Register `fn` (which returns a result dict) as a command of `app` that renders its result."""
    def decorate(fn: Callable[..., dict]):
        @functools.wraps(fn)
        def wrapper(*args, **kw):
            _run(fn, *args, **kw)
        app.command(name, **kwargs)(wrapper)
        return fn
    return decorate


def group(name: str | None, help: str) -> typer.Typer:
    return typer.Typer(name=name, help=help, no_args_is_help=True, add_completion=False,
                       pretty_exceptions_show_locals=False)


root = group(None, "drift design exploration tracker CLI")


def variant_id_option(required: bool = False, help: str | None = None, name: str = "--variant-id"):
    return typer.Option(... if required else None, name, min=1, help=help, show_default=False)


"""cli/cmd_notes.py — `drift note ...`: Claude's side of design notes (author claude)."""

import typer

from drift.cli.common import EntityType, command, error, group, message
from drift.db import notes as notes_db

app = group("note", "Design note commands")


@command(app, "add", help="Add a note to a screen, component or flow")
def add(
    text: str = typer.Argument(..., help="The note"),
    type: EntityType = typer.Option(..., "--type"),
    id: int = typer.Option(..., "--id"),
    variant: int | None = typer.Option(None, "--variant", min=1, help="Variant id this note is about"),
    handoff: bool = typer.Option(False, "--handoff", help="A handoff note (for whoever builds this), not a review note"),
) -> dict:
    note = notes_db.add_note(type, id, text, "handoff" if handoff else "review", "claude", variant_id=variant)
    return message(f"Note n#{note['id']} added to {type} #{id}.", note)


@command(app, "resolve", help="Mark a note resolved")
def resolve(id: int = typer.Option(..., "--id")) -> dict:
    note = notes_db.set_resolved(id, True, "claude")
    if note is None:
        return error(f"Note {id} not found.")
    return message(f"Note n#{note['id']} resolved.", note)

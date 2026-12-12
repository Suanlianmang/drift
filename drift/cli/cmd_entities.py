"""
cli/cmd_entities.py — screens / components / flows subcommands.

entity_app() builds the same command surface for each entity type
(list/add/show/set-status/...), plus a couple of type-specific commands
(set-parent and set-variant-type on screens; link/unlink on components and flows).
"""

import inspect
from typing import Literal, get_args

import typer

from drift.cli.common import command, error, group, lines, message, place_design_file, variant_id_option
from drift.db import deltas as deltas_db
from drift.db import entities as entities_db
from drift.db import screen_types as screen_types_db
from drift.db import variants as variants_db
from drift.db.deltas import VALID_OUTCOME_TYPES

Status = Literal["exploring", "approved", "finalised"]
DeltaType = Literal["layout", "copy", "color", "spacing", "interaction", "other"]
Outcome = Literal["accepted", "rejected", "revised"]
assert set(get_args(Outcome)) == set(VALID_OUTCOME_TYPES), "Outcome must match db.deltas.VALID_OUTCOME_TYPES"

_ID = typer.Option(..., "--id")


def _own_variant(entity_type: str, variant_id: int) -> dict:
    """{"variant": v} when the variant is of this entity type; else an error result."""
    v = variants_db.get_variant(variant_id)
    if v is None:
        text = f"Error: {entity_type.capitalize()} variant {variant_id} not found."
    elif v["entity_type"] != entity_type:
        text = (f"Error: variant {variant_id} is a {v['entity_type']} variant; "
                f"use `drift {v['entity_type']}s <command>`.")
    else:
        return {"variant": v}
    return {"kind": "error", "text": text, "data": {"error": text}}


def _resolve_id_or_name(entity_type: str, value: str) -> int:
    try:
        return int(value)
    except ValueError:
        pass
    item = entities_db.get_entity_by_name(entity_type, value)
    if item is None:
        raise ValueError(f"{entity_type.capitalize()} {value!r} not found")
    return item["id"]


def _not_found(entity_type: str, entity_id) -> dict:
    return error(f"{entity_type.capitalize()} {entity_id} not found.")


def entity_app(entity_type: str) -> typer.Typer:
    group_name = f"{entity_type}s"
    app = group(group_name, f"{entity_type.capitalize()} commands")
    title = entity_type.capitalize()

    def update(entity_id: int, suffix: str, **fields) -> dict:
        item = entities_db.update_entity(entity_type, entity_id, **fields)
        if item is None:
            return _not_found(entity_type, entity_id)
        return message(f"{title} #{item['id']} {suffix.format(**item)}", item)

    @command(app, "list", help=f"List all {group_name}")
    def list_() -> dict:
        items = entities_db.list_entities(entity_type)
        return {"kind": "entity_list", "entity_type": entity_type, "items": items, "data": items}

    @command(app, "add", help=f"Create a new {entity_type}")
    def add(
        name: str = typer.Option(..., "--name"),
        description: str | None = typer.Option(None, "--description"),
        usage: str | None = typer.Option(None, "--usage"),
        file: str | None = typer.Option(None, "--file", help="First variant file (optional)"),
        screen_type: str | None = typer.Option(
            None, "--screen-type", hidden=entity_type != "screen",
            help="Screen type name of the first variant (needed when the project has more than one)"),
        force: bool = typer.Option(False, "--force", hidden=entity_type != "component",
                                   help="Skip late-extraction guard"),
    ) -> dict:
        if screen_type is not None and entity_type != "screen":
            return error("--screen-type is for screens only.")
        if entity_type == "component" and not force:
            finalized = [s for s in entities_db.list_entities("screen") if s["status"] in ("approved", "finalised")]
            if len(finalized) < 2:
                return error("Warning: fewer than 2 approved/finalised screens exist. Components should be "
                             "extracted only when the same UI is confirmed in 2+ screens. Use --force to register anyway.")
        screen_type_id = screen_types_db.resolve(screen_type) if file and entity_type == "screen" else None
        stored, file_lines = None, []
        if file:
            try:
                stored, file_lines = place_design_file(file)
            except ValueError as exc:
                return error(str(exc))
        item = entities_db.create_entity(entity_type, name, description, usage)
        out = [f"Created {entity_type} #{item['id']}: {item['name']}"]
        if stored:
            variant = variants_db.create_variant(entity_type, item["id"], stored, label="v1", screen_type_id=screen_type_id)
            item = variants_db.select_variant(variant["id"])
            out += [f"  {line}" for line in file_lines]
            out += [f"  Added variant #{variant['id']}: {stored}", f"  Selected: {stored}"]
            from drift.cli.cmd_quality import run_scan
            run_scan()
        return lines(out, item)

    @command(app, "show", help=f"Show full {entity_type} detail")
    def show(id: int = _ID) -> dict:
        item = entities_db.get_entity(entity_type, id)
        if item is None:
            return _not_found(entity_type, id)
        return {"kind": "entity_detail", "entity_type": entity_type, "item": item, "data": item}

    @command(app, "set-status", help="Update status")
    def set_status(id: int = _ID, status: Status = typer.Option(..., "--status")) -> dict:
        return update(id, "status → {status}", status=status)

    @command(app, "set-rationale", help="Set rationale")
    def set_rationale(id: int = _ID, rationale: str = typer.Option(..., "--rationale")) -> dict:
        return update(id, "rationale updated.", rationale=rationale)

    @command(app, "set-description", help="Update description")
    def set_description(id: int = _ID, description: str = typer.Option(..., "--description")) -> dict:
        return update(id, "description updated.", description=description)

    @command(app, "rename", help="Rename")
    def rename(id: int = _ID, name: str = typer.Option(..., "--name")) -> dict:
        return update(id, "renamed to: {name}", name=name)

    @command(app, "set-hypothesis", help="Set working hypothesis")
    def set_hypothesis(id: int = _ID, hypothesis: str = typer.Option(..., "--hypothesis")) -> dict:
        return update(id, "hypothesis updated.", hypothesis=hypothesis)

    @command(app, "set-focus", help="Set attention focus area")
    def set_focus(id: int = _ID, area: str = typer.Option(..., "--area")) -> dict:
        return update(id, "focus updated.", focus=area)

    @command(app, "needs-review", help="Mark for human review")
    def needs_review(id: int = _ID) -> dict:
        return update(id, "marked for review.", needs_review=1)

    @command(app, "clear-needs-review", help="Clear review flag")
    def clear_needs_review(id: int = _ID) -> dict:
        return update(id, "review cleared.", needs_review=0)

    @command(app, "delete", help="Delete and cascade variants")
    def delete(id: int = _ID) -> dict:
        if not entities_db.delete_entity(entity_type, id):
            return _not_found(entity_type, id)
        return message(f"{title} #{id} deleted.", {"deleted": True})

    @command(app, "record-outcome", help="Record outcome on a delta")
    def record_outcome(delta_id: int = typer.Option(..., "--delta-id"),
                       outcome: Outcome = typer.Option(..., "--outcome")) -> dict:
        delta = deltas_db.update_delta_outcome(delta_id, outcome)
        if delta is None:
            return error(f"Delta {delta_id} not found.")
        return message(f"Delta #{delta_id} outcome recorded.", delta)

    @command(app, "select-variant", help="Set variant as selected")
    def select_variant(
        variant_id: int | None = variant_id_option(),
        id: int | None = typer.Option(None, "--id"),
        file: str | None = typer.Option(None, "--file"),
        rationale: str | None = typer.Option(None, "--rationale", help="Override the rationale carried onto the parent"),
    ) -> dict:
        if variant_id is None:
            if id is None or file is None:
                return error("Provide --variant-id or both --id and --file.")
            entity = entities_db.get_entity(entity_type, id)
            if entity is None:
                return _not_found(entity_type, id)
            match = next((v for v in entity["variants"] if v["file"] == file), None)
            if match is None:
                return error(f"No variant with file '{file}' on {entity_type} #{id}.")
            variant_id = match["id"]
        else:
            own = _own_variant(entity_type, variant_id)
            if "variant" not in own:
                return own
        item = variants_db.select_variant(variant_id)

        # Carry the variant's rationale onto the parent when the parent has
        # none yet; --rationale always overrides; never clobber a non-empty
        # parent rationale silently.
        selected = next((v for v in item["variants"] if v["id"] == variant_id), None)
        if rationale:
            item = entities_db.update_entity(entity_type, item["id"], rationale=rationale)
        elif not item.get("rationale") and selected and selected.get("rationale"):
            item = entities_db.update_entity(entity_type, item["id"], rationale=selected["rationale"])
        return message(f"Selected variant {variant_id} on {entity_type} #{item['id']}: {item['selected_file']}", item)

    def variant_command(name: str, help: str):
        """A command on one of this type's own variants: refuses another type's variant id."""
        def decorate(fn):
            def wrapped(variant_id: int, **kw) -> dict:
                own = _own_variant(entity_type, variant_id)
                return own if "variant" not in own else fn(variant_id, **kw)
            wrapped.__signature__ = inspect.signature(fn)
            wrapped.__name__ = fn.__name__
            return command(app, name, help=help)(wrapped)
        return decorate

    @variant_command("set-variant-rationale", "Set rationale on a variant")
    def set_variant_rationale(variant_id: int = variant_id_option(required=True),
                              rationale: str = typer.Option(..., "--rationale")) -> dict:
        v = variants_db.update_variant(variant_id, rationale=rationale)
        return message(f"{title} variant #{v['id']} rationale updated.", v)

    @variant_command("flag-variant", "Flag a variant as needs-revision")
    def flag_variant(variant_id: int = variant_id_option(required=True),
                     reason: str | None = typer.Option(None, "--reason")) -> dict:
        v = variants_db.update_variant(variant_id, flag="needs-revision", flag_reason=reason)
        return message(f"{title} variant #{v['id']} flagged: needs-revision", v)

    @variant_command("unflag-variant", "Clear flag on a variant")
    def unflag_variant(variant_id: int = variant_id_option(required=True)) -> dict:
        v = variants_db.update_variant(variant_id, flag=None, flag_reason=None)
        return message(f"{title} variant #{v['id']} unflagged.", v)

    @variant_command("remove-variant", "Delete a variant")
    def remove_variant(variant_id: int = variant_id_option(required=True)) -> dict:
        variants_db.delete_variant(variant_id)
        return message(f"{title} variant #{variant_id} removed.", {"deleted": True})

    @variant_command("move-variant", "Move a variant to a different parent")
    def move_variant(variant_id: int = variant_id_option(required=True), to_id: int = typer.Option(..., "--to")) -> dict:
        v = variants_db.move_variant(variant_id, to_id)
        return message(f"{title} variant #{v['id']} moved to #{to_id}.", v)

    @command(app, "change", help="Record a design change delta")
    def change(
        id: int = _ID,
        type: DeltaType = typer.Option(..., "--type"),
        target: str = typer.Option(..., "--target"),
        from_val: str | None = typer.Option(None, "--from"),
        to_val: str | None = typer.Option(None, "--to"),
        reason: str | None = typer.Option(None, "--reason"),
    ) -> dict:
        prior = [d for d in deltas_db.list_deltas(entity_type, id) if d.get("target") == target]
        warn = (f"Warning: target \"{target}\" was changed {len(prior)} time(s) before — check for regressions.\n"
                if prior else "")
        delta = deltas_db.add_delta(entity_type=entity_type, entity_id=id, type=type, target=target,
                                    from_val=from_val, to_val=to_val, reason=reason)
        return message(f"{warn}Recorded change on {entity_type} #{id}: {type} on \"{target}\" (delta #{delta['id']})", delta)

    if entity_type == "screen":
        @variant_command("set-variant-type", "Give a screen variant another screen type")
        def set_variant_type(variant_id: int = variant_id_option(required=True),
                             screen_type: str = typer.Option(..., "--screen-type")) -> dict:
            v = variants_db.set_screen_type(variant_id, screen_types_db.resolve(screen_type))
            return message(f"Screen variant #{v['id']} is now {screen_type}.", v)

        @command(app, "set-na", help="Mark a screen as not needing a variant of a screen type")
        def set_na(id: int = _ID, screen_type: str = typer.Option(..., "--screen-type")) -> dict:
            if entities_db.get_entity(entity_type, id) is None:
                return _not_found(entity_type, id)
            result = screen_types_db.set_na(id, screen_type)
            return message(f"Screen #{id} is N/A for {screen_type}.", result)

        @command(app, "clear-na", help="Remove a screen's N/A mark for a screen type")
        def clear_na(id: int = _ID, screen_type: str = typer.Option(..., "--screen-type")) -> dict:
            if entities_db.get_entity(entity_type, id) is None:
                return _not_found(entity_type, id)
            result = screen_types_db.clear_na(id, screen_type)
            return message(f"Screen #{id} is no longer N/A for {screen_type}.", result)

        @command(app, "set-parent", help="Set or clear screen parent")
        def set_parent(id: int = _ID, parent: int | None = typer.Option(None, "--parent")) -> dict:
            item = entities_db.set_screen_parent(id, parent)
            if item is None:
                return _not_found(entity_type, id)
            text = f"Screen #{item['id']} parent cleared." if parent is None else f"Screen #{item['id']} parent → #{parent}"
            return message(text, item)

    else:
        @command(app, "link", help=f"Link {entity_type} to a screen")
        def link(id: str = typer.Option(..., "--id"), screen: str = typer.Option(..., "--screen")) -> dict:
            entity_id, screen_id = _resolve_id_or_name(entity_type, id), _resolve_id_or_name("screen", screen)
            (entities_db.link_component_screen if entity_type == "component" else entities_db.link_flow_screen)(entity_id, screen_id)
            return message(f"Linked {entity_type} #{entity_id} to screen #{screen_id}.", {"linked": True})

        @command(app, "unlink", help=f"Unlink {entity_type} from a screen")
        def unlink(id: str = typer.Option(..., "--id"), screen: str = typer.Option(..., "--screen")) -> dict:
            entity_id, screen_id = _resolve_id_or_name(entity_type, id), _resolve_id_or_name("screen", screen)
            unlink_fn = entities_db.unlink_component_screen if entity_type == "component" else entities_db.unlink_flow_screen
            if not unlink_fn(entity_id, screen_id):
                return error(f"Link between {entity_type} #{entity_id} and screen #{screen_id} not found.")
            return message(f"Unlinked {entity_type} #{entity_id} from screen #{screen_id}.", {"deleted": True})

    return app

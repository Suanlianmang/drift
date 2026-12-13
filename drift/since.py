"""
since.py — the "since last context" block: what changed after the previous `drift context` run.

Board verdicts, new variants, design files edited outside drift (file mtime), and element param
edits, and notes the user added or resolved. A removed variant leaves no record, so removals are not reported. Stamps the new read time.
"""

from drift import clock, paths
from drift.db import context_reads, notes
from drift.db.entities import ENTITY_TYPES, FK_COLUMN


def since_last_context(entity_type: str | None = None, entity_id: int | None = None,
                       variants: list[dict] | None = None) -> dict | None:
    """Changes since the previous run for this scope (the whole project when no entity), then stamp now.
    variants: the entity's current variants, whose files are checked for edits.

    None on the first run. Otherwise {last_read_at, board, variants_added, files_edited, element_edits,
    notes_added, notes_resolved}.
    """
    assert (entity_type is None) == (entity_id is None), "give both entity_type and entity_id, or neither"
    assert entity_type is None or entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"
    scope = ("project", 0) if entity_type is None else (entity_type, entity_id)

    previous = context_reads.last_read(*scope)
    current = context_reads.stamp(*scope)
    if previous is None:
        return None
    last_read_at = previous["read_at"]
    deltas = (previous["last_delta_id"], current["last_delta_id"])
    variant_window = (previous["last_variant_id"], current["last_variant_id"])
    edits = (previous["last_element_history_id"], current["last_element_history_id"])
    note_window = (previous["last_note_id"], current["last_note_id"])

    added = context_reads.variants_added_since(*variant_window, entity_type, entity_id) \
        if entity_type in (None, *FK_COLUMN) else []
    return {
        "last_read_at": last_read_at,
        "board": context_reads.board_deltas_since(*deltas, entity_type, entity_id),
        "variants_added": added,
        "files_edited": _files_edited(last_read_at, variants or [], {v["id"] for v in added}),
        "element_edits": context_reads.element_edits_since(*edits, entity_type, entity_id),
        "notes_added": notes.notes_added_since(*note_window, entity_type, entity_id),
        "notes_resolved": notes.notes_resolved_since(last_read_at, entity_type, entity_id),
    }


def _files_edited(last_read_at: str, variants: list[dict], added_ids: set[int]) -> list[dict]:
    """Design files of these variants modified after the stamp (a project-wide run passes none)."""
    # The stamp has one-second resolution, so a hand edit in the stamp's own second counts as seen.
    threshold = clock.to_epoch(last_read_at) + 1
    edited = []
    for variant in variants:
        path = paths.DESIGN_DIR / variant["file"]
        if variant["id"] in added_ids or not path.is_file():
            continue
        if path.stat().st_mtime >= threshold:
            edited.append({"variant_id": variant["id"], "file": variant["file"], "label": variant.get("label")})
    return edited

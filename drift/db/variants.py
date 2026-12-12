"""
db/variants.py — CRUD for the variants table.

One table holds the variants of screens and components; each row has
exactly one parent column set. Flows have no variants. After create, a variant is addressed by its
plain id alone.
"""

from drift.db import get_db, screen_types
from drift.db.entities import FK_COLUMN, TABLE, VARIANT_TYPES, assert_open, get_entity, variant_dict

_VALID_FIELDS = {"label", "ui_description", "notes", "rationale", "flag", "flag_reason"}
_VALID_FLAGS = {None, "needs-revision"}


def _assert_entity_type(entity_type: str) -> None:
    if entity_type == "flow":
        raise ValueError("flows have no variants: a flow is steps (screens) joined by arrows.")
    assert entity_type in VARIANT_TYPES, f"Invalid entity_type: {entity_type!r}"


def _assert_positive_id(value: int, label: str) -> None:
    assert isinstance(value, int), f"{label} must be int: {value!r}"
    assert value > 0, f"{label} must be positive: {value}"


def _fetch(conn, variant_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM variants WHERE id = ?", (variant_id,)).fetchone()
    return None if row is None else variant_dict(row)


def create_variant(entity_type: str, entity_id: int, file: str, label: str | None = None,
                    ui_description: str | None = None, notes: str | None = None,
                    rationale: str | None = None, db_path=None, screen_type_id: int | None = None) -> dict:
    """Insert a new variant for an entity. Returns the variant as a dict.

    A screen variant needs a screen type; with none given it takes the
    project's only type, and refuses when the project has several.
    """
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")
    assert file and file.strip(), "file must not be empty"
    if entity_type != "screen" and screen_type_id is not None:
        raise ValueError("only screen variants have a screen type.")
    if entity_type == "screen" and screen_type_id is None:
        try:
            screen_type_id = screen_types.resolve(None, db_path)
        except ValueError:
            raise ValueError("screen variants need a screen type.") from None

    fk = FK_COLUMN[entity_type]
    conn = get_db(db_path)
    exists = conn.execute(f"SELECT 1 FROM {TABLE[entity_type]} WHERE id = ?", (entity_id,)).fetchone()
    if exists is None:
        conn.close()
        raise ValueError(f"{entity_type.capitalize()} {entity_id} not found")
    try:
        assert_open(conn, entity_type, entity_id)
    except ValueError:
        conn.close()
        raise

    if screen_type_id is not None and not _screen_type_exists(conn, screen_type_id):
        conn.close()
        raise ValueError(f"screen type {screen_type_id} not found.")
    cursor = conn.execute(
        f"INSERT INTO variants ({fk}, file, label, ui_description, notes, rationale, screen_type_id) "
        f"VALUES (?, ?, ?, ?, ?, ?, ?)",
        (entity_id, file.strip(), label, ui_description, notes, rationale, screen_type_id),
    )
    variant_id = cursor.lastrowid
    assert variant_id is not None, "INSERT into variants returned no rowid"
    if screen_type_id is not None:
        screen_types.clear_na_in(conn, entity_id, screen_type_id)  # a variant of the type means it is not N/A
    conn.commit()
    variant = _fetch(conn, variant_id)
    conn.close()
    assert variant is not None, f"Newly created variant {variant_id} not found"
    return variant


def _screen_type_exists(conn, screen_type_id: int) -> bool:
    return conn.execute("SELECT 1 FROM screen_types WHERE id = ?", (screen_type_id,)).fetchone() is not None


def set_screen_type(variant_id: int, screen_type_id: int, db_path=None) -> dict | None:
    """Give a screen variant another screen type. None when the variant is missing."""
    _assert_positive_id(variant_id, "variant_id")
    _assert_positive_id(screen_type_id, "screen_type_id")
    conn = get_db(db_path)
    try:
        variant = _fetch(conn, variant_id)
        if variant is None:
            return None
        if variant["entity_type"] != "screen":
            raise ValueError("only screen variants have a screen type.")
        assert_open(conn, "screen", variant["screen_id"])
        if not _screen_type_exists(conn, screen_type_id):
            raise ValueError(f"screen type {screen_type_id} not found.")
        conn.execute("UPDATE variants SET screen_type_id = ? WHERE id = ?", (screen_type_id, variant_id))
        screen_types.clear_na_in(conn, variant["screen_id"], screen_type_id)
        conn.commit()
        updated = _fetch(conn, variant_id)
    finally:
        conn.close()
    assert updated is not None, f"variant {variant_id} missing after update"
    return updated


def get_variant(variant_id: int, db_path=None) -> dict | None:
    """The variant with this id (any type), or None."""
    _assert_positive_id(variant_id, "variant_id")
    conn = get_db(db_path)
    variant = _fetch(conn, variant_id)
    conn.close()
    return variant


def select_variant(variant_id: int, db_path=None) -> dict | None:
    """Set a variant's file as the parent entity's selected_file.

    Returns the updated parent entity dict, or None if the variant is not found.
    """
    variant = get_variant(variant_id, db_path)
    if variant is None:
        return None
    entity_type, entity_id = variant["entity_type"], variant["entity_id"]
    assert variant["file"], "variant has empty file"

    conn = get_db(db_path)
    try:
        assert_open(conn, entity_type, entity_id)
        conn.execute(f"UPDATE {TABLE[entity_type]} SET selected_file = ? WHERE id = ?", (variant["file"], entity_id))
        conn.commit()
    finally:
        conn.close()
    return get_entity(entity_type, entity_id, db_path)


def update_variant(variant_id: int, db_path=None, **fields) -> dict | None:
    """Update allowed fields on a variant. Returns updated variant or None."""
    _assert_positive_id(variant_id, "variant_id")
    assert fields, "at least one field required"
    # Whitelist gates what column names get interpolated into the UPDATE
    # below — must be an unconditional check (raise), not assert (stripped
    # under python -O), the same reasoning as db/entities.py's update_entity.
    unknown = set(fields) - _VALID_FIELDS
    if unknown:
        raise ValueError(f"unknown variant fields: {unknown}")
    if "flag" in fields and fields["flag"] not in _VALID_FLAGS:
        raise ValueError(f"invalid flag: {fields['flag']!r}")

    assignments = ", ".join(f"{c} = ?" for c in fields)
    values = list(fields.values()) + [variant_id]

    conn = get_db(db_path)
    try:
        variant = _fetch(conn, variant_id)
        if variant is None:
            return None
        assert_open(conn, variant["entity_type"], variant["entity_id"])
        conn.execute(f"UPDATE variants SET {assignments} WHERE id = ?", values)
        conn.commit()
        return _fetch(conn, variant_id)
    finally:
        conn.close()


def _unselect(conn, variant: dict) -> None:
    """The variant left its parent: the parent no longer has it selected."""
    conn.execute(f"UPDATE {TABLE[variant['entity_type']]} SET selected_file = NULL WHERE id = ? AND selected_file = ?",
                 (variant["entity_id"], variant["file"]))


def delete_variant(variant_id: int, db_path=None) -> bool:
    """Delete a variant by id. Returns True if a row was deleted."""
    _assert_positive_id(variant_id, "variant_id")
    conn = get_db(db_path)
    try:
        variant = _fetch(conn, variant_id)
        if variant is None:
            return False
        assert_open(conn, variant["entity_type"], variant["entity_id"])
        conn.execute("DELETE FROM variants WHERE id = ?", (variant_id,))
        _unselect(conn, variant)
        conn.commit()
        return True
    finally:
        conn.close()


# Same operation under the CLI's verb (`remove-variant`).
remove_variant = delete_variant


def move_variant(variant_id: int, to_entity_id: int, db_path=None) -> dict | None:
    """Move a variant to a different parent entity of its own type. None if the variant is missing."""
    _assert_positive_id(variant_id, "variant_id")
    _assert_positive_id(to_entity_id, "to_entity_id")

    conn = get_db(db_path)
    variant = _fetch(conn, variant_id)
    if variant is None:
        conn.close()
        return None
    entity_type = variant["entity_type"]
    exists = conn.execute(f"SELECT 1 FROM {TABLE[entity_type]} WHERE id = ?", (to_entity_id,)).fetchone()
    if exists is None:
        conn.close()
        raise ValueError(f"{entity_type.capitalize()} {to_entity_id} not found")
    try:
        assert_open(conn, entity_type, variant["entity_id"])
        assert_open(conn, entity_type, to_entity_id)
    except ValueError:
        conn.close()
        raise

    conn.execute(f"UPDATE variants SET {FK_COLUMN[entity_type]} = ? WHERE id = ?", (to_entity_id, variant_id))
    _unselect(conn, variant)
    if variant.get("screen_type_id") is not None:
        screen_types.clear_na_in(conn, to_entity_id, variant["screen_type_id"])
    conn.commit()
    moved = _fetch(conn, variant_id)
    conn.close()
    return moved


def update_variant_screenshot(variant_id: int, screenshot_path: str, db_path=None) -> bool:
    """Set the screenshot field on a variant."""
    _assert_positive_id(variant_id, "variant_id")
    conn = get_db(db_path)
    cursor = conn.execute("UPDATE variants SET screenshot = ? WHERE id = ?", (screenshot_path, variant_id))
    conn.commit()
    conn.close()
    return cursor.rowcount > 0

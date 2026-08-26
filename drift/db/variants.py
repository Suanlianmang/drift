"""
db/variants.py — CRUD for screen_variants / component_variants / flow_variants.

Generic over entity_type for the same reason as db/entities.py: the three
variant tables are identical in shape.
"""

from drift.db import get_db, row_to_dict
from drift.db.entities import ENTITY_TYPES, VARIANT_TABLE, FK_COLUMN, TABLE

_VALID_FIELDS = {"label", "ui_description", "notes", "rationale", "flag", "flag_reason"}
_VALID_FLAGS = {None, "needs-revision"}


def _assert_entity_type(entity_type: str) -> None:
    assert entity_type in ENTITY_TYPES, f"Invalid entity_type: {entity_type!r}"


def _assert_positive_id(value: int, label: str) -> None:
    assert isinstance(value, int), f"{label} must be int: {value!r}"
    assert value > 0, f"{label} must be positive: {value}"


def create_variant(entity_type: str, entity_id: int, file: str, label: str | None = None,
                    ui_description: str | None = None, notes: str | None = None,
                    rationale: str | None = None, db_path=None) -> dict:
    """Insert a new variant for an entity. Returns the variant as a dict."""
    _assert_entity_type(entity_type)
    _assert_positive_id(entity_id, "entity_id")
    assert file and file.strip(), "file must not be empty"

    table = VARIANT_TABLE[entity_type]
    fk = FK_COLUMN[entity_type]
    parent_table = TABLE[entity_type]

    conn = get_db(db_path)
    exists = conn.execute(f"SELECT 1 FROM {parent_table} WHERE id = ?", (entity_id,)).fetchone()
    if exists is None:
        conn.close()
        raise ValueError(f"{entity_type.capitalize()} {entity_id} not found")

    cursor = conn.execute(
        f"INSERT INTO {table} ({fk}, file, label, ui_description, notes, rationale) "
        f"VALUES (?, ?, ?, ?, ?, ?)",
        (entity_id, file.strip(), label, ui_description, notes, rationale),
    )
    variant_id = cursor.lastrowid
    assert variant_id is not None, f"INSERT into {table} returned no rowid"
    conn.commit()

    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (variant_id,)).fetchone()
    conn.close()
    assert row is not None, f"Newly created variant {variant_id} not found"
    return row_to_dict(row)


def select_variant(entity_type: str, variant_id: int, db_path=None) -> dict | None:
    """Set a variant's file as the parent entity's selected_file.

    Returns the updated parent entity dict, or None if the variant is not found.
    """
    _assert_entity_type(entity_type)
    _assert_positive_id(variant_id, "variant_id")

    table = VARIANT_TABLE[entity_type]
    fk = FK_COLUMN[entity_type]
    parent_table = TABLE[entity_type]

    conn = get_db(db_path)
    row = conn.execute(f"SELECT {fk} AS entity_id, file FROM {table} WHERE id = ?", (variant_id,)).fetchone()
    if row is None:
        conn.close()
        return None

    entity_id = row["entity_id"]
    file = row["file"]
    assert entity_id is not None, "variant has null parent id"
    assert file, "variant has empty file"

    conn.execute(
        f"UPDATE {parent_table} SET selected_file = ? WHERE id = ?", (file, entity_id)
    )
    conn.commit()
    conn.close()

    from drift.db.entities import get_entity
    return get_entity(entity_type, entity_id, db_path)


def update_variant(entity_type: str, variant_id: int, db_path=None, **fields) -> dict | None:
    """Update allowed fields on a variant. Returns updated variant or None."""
    _assert_entity_type(entity_type)
    _assert_positive_id(variant_id, "variant_id")
    assert fields, "at least one field required"
    unknown = set(fields) - _VALID_FIELDS
    assert not unknown, f"unknown variant fields: {unknown}"
    if "flag" in fields:
        assert fields["flag"] in _VALID_FLAGS, f"invalid flag: {fields['flag']!r}"

    table = VARIANT_TABLE[entity_type]
    assignments = ", ".join(f"{c} = ?" for c in fields)
    values = list(fields.values()) + [variant_id]

    conn = get_db(db_path)
    cursor = conn.execute(f"UPDATE {table} SET {assignments} WHERE id = ?", values)
    if cursor.rowcount == 0:
        conn.close()
        return None
    conn.commit()
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (variant_id,)).fetchone()
    conn.close()
    return row_to_dict(row)


def delete_variant(entity_type: str, variant_id: int, db_path=None) -> bool:
    """Delete a variant by id. Returns True if a row was deleted."""
    _assert_entity_type(entity_type)
    _assert_positive_id(variant_id, "variant_id")
    table = VARIANT_TABLE[entity_type]

    conn = get_db(db_path)
    cursor = conn.execute(f"DELETE FROM {table} WHERE id = ?", (variant_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def move_variant(entity_type: str, variant_id: int, to_entity_id: int, db_path=None) -> dict | None:
    """Move a variant to a different parent entity of the same type."""
    _assert_entity_type(entity_type)
    _assert_positive_id(variant_id, "variant_id")
    _assert_positive_id(to_entity_id, "to_entity_id")

    table = VARIANT_TABLE[entity_type]
    fk = FK_COLUMN[entity_type]
    parent_table = TABLE[entity_type]

    conn = get_db(db_path)
    exists = conn.execute(f"SELECT 1 FROM {parent_table} WHERE id = ?", (to_entity_id,)).fetchone()
    if exists is None:
        conn.close()
        raise ValueError(f"{entity_type.capitalize()} {to_entity_id} not found")

    cursor = conn.execute(f"UPDATE {table} SET {fk} = ? WHERE id = ?", (to_entity_id, variant_id))
    if cursor.rowcount == 0:
        conn.close()
        return None
    conn.commit()
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (variant_id,)).fetchone()
    conn.close()
    return row_to_dict(row)


def update_variant_screenshot(entity_type: str, variant_id: int, screenshot_path: str, db_path=None) -> bool:
    """Set the screenshot field on a variant of a known type."""
    _assert_entity_type(entity_type)
    _assert_positive_id(variant_id, "variant_id")
    table = VARIANT_TABLE[entity_type]

    conn = get_db(db_path)
    cursor = conn.execute(f"UPDATE {table} SET screenshot = ? WHERE id = ?", (screenshot_path, variant_id))
    conn.commit()
    conn.close()
    return cursor.rowcount > 0


def update_any_variant_screenshot(variant_id: int, screenshot_path: str, db_path=None) -> bool:
    """Set the screenshot field on a variant, trying all three variant tables."""
    _assert_positive_id(variant_id, "variant_id")
    for entity_type in ENTITY_TYPES:
        if update_variant_screenshot(entity_type, variant_id, screenshot_path, db_path):
            return True
    return False

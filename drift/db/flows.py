"""
db/flows.py — a flow's steps: screens placed in the flow, a screen may appear
more than once. The arrows between steps are not stored: flows.py derives them
from the links in the design files.

Steps are ordered by `position` (0..n-1, kept compact): it numbers them and
orders the rows of the board layout. Every write returns the flow's new graph.
"""

import sqlite3

from drift.db import get_db, row_to_dict, screen_types
from drift.db import entities as _entities

ScreenFiles = dict[int, str | None]


def _assert_positive_id(value: int, label: str) -> None:
    assert isinstance(value, int) and not isinstance(value, bool), f"{label} must be int: {value!r}"
    assert value > 0, f"{label} must be positive: {value}"


def _screen_files(conn: sqlite3.Connection, screen_id: int, selected: str | None, type_ids: list[int]) -> ScreenFiles:
    """Per screen type: the file a flow shows for this screen. The chosen variant when it is of that
    type, else that type's first variant, else None."""
    rows = conn.execute("SELECT file, screen_type_id FROM variants WHERE screen_id = ? ORDER BY id", (screen_id,)).fetchall()
    out: ScreenFiles = {}
    for t in type_ids:
        files = [r["file"] for r in rows if r["screen_type_id"] == t]
        out[t] = selected if selected in files else (files[0] if files else None)
    return out


def graph_in(conn: sqlite3.Connection, flow_id: int) -> dict:
    """{"steps": [...]} for a flow. A step carries its screen's name, status and,
    per screen type id, the file shown (`files`) and whether the screen is N/A for it (`na`)."""
    type_ids = [r["id"] for r in conn.execute("SELECT id FROM screen_types ORDER BY width, height, id")]
    steps = []
    for r in conn.execute(
        "SELECT fs.id, fs.screen_id, fs.position, s.name, s.status, s.selected_file "
        "FROM flow_steps fs JOIN screens s ON s.id = fs.screen_id WHERE fs.flow_id = ? ORDER BY fs.position, fs.id",
        (flow_id,),
    ):
        step = row_to_dict(r)
        step["files"] = {str(k): v for k, v in _screen_files(conn, r["screen_id"], r["selected_file"], type_ids).items()}
        step["na"] = sorted(screen_types.na_type_ids_in(conn, r["screen_id"]))
        steps.append(step)
    return {"steps": steps}


def _compact(conn: sqlite3.Connection, flow_id: int) -> None:
    ids = [r["id"] for r in conn.execute("SELECT id FROM flow_steps WHERE flow_id = ? ORDER BY position, id", (flow_id,))]
    conn.executemany("UPDATE flow_steps SET position = ? WHERE id = ?", [(i, s) for i, s in enumerate(ids)])


def _step_flow(conn: sqlite3.Connection, step_id: int) -> int:
    row = conn.execute("SELECT flow_id FROM flow_steps WHERE id = ?", (step_id,)).fetchone()
    if row is None:
        raise ValueError(f"Step {step_id} not found")
    return row["flow_id"]


def _run(db_path, fn, in_flow: int | None = None) -> dict:
    """Run a graph write. With in_flow, refuse (and roll back) when the step belongs to another flow."""
    conn = get_db(db_path)
    try:
        flow_id = fn(conn)
        if in_flow is not None and flow_id != in_flow:
            raise ValueError(f"Not in flow {in_flow}")
        _entities.assert_open(conn, "flow", flow_id)  # a finalised flow is locked: roll the change back
        conn.commit()
        return graph_in(conn, flow_id)
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_step(flow_id: int, screen_id: int, after: int | None = None, db_path=None) -> dict:
    """Place a screen in the flow as a new step: right after step `after` in order, or last without it.
    Returns {"step_id", **graph}."""
    _assert_positive_id(flow_id, "flow_id")
    _assert_positive_id(screen_id, "screen_id")
    made = {}

    def fn(conn):
        if conn.execute("SELECT 1 FROM flows WHERE id = ?", (flow_id,)).fetchone() is None:
            raise ValueError(f"Flow {flow_id} not found")
        if conn.execute("SELECT 1 FROM screens WHERE id = ?", (screen_id,)).fetchone() is None:
            raise ValueError(f"Screen {screen_id} not found")
        if after is not None:
            if _step_flow(conn, after) != flow_id:
                raise ValueError(f"Step {after} is not in flow {flow_id}")
            pos = conn.execute("SELECT position FROM flow_steps WHERE id = ?", (after,)).fetchone()["position"] + 1
            conn.execute("UPDATE flow_steps SET position = position + 1 WHERE flow_id = ? AND position >= ?", (flow_id, pos))
        else:
            last = conn.execute("SELECT position FROM flow_steps WHERE flow_id = ? ORDER BY position DESC, id DESC LIMIT 1",
                                (flow_id,)).fetchone()
            pos = 0 if last is None else last["position"] + 1
        made["step_id"] = conn.execute("INSERT INTO flow_steps (flow_id, screen_id, position) VALUES (?, ?, ?)",
                                       (flow_id, screen_id, pos)).lastrowid
        _compact(conn, flow_id)
        return flow_id

    graph = _run(db_path, fn)
    return {"step_id": made["step_id"], **graph}


def remove_step(step_id: int, db_path=None, in_flow: int | None = None) -> dict:
    """Take a step out of its flow."""
    _assert_positive_id(step_id, "step_id")

    def fn(conn):
        flow_id = _step_flow(conn, step_id)
        conn.execute("DELETE FROM flow_steps WHERE id = ?", (step_id,))
        _compact(conn, flow_id)
        return flow_id

    return _run(db_path, fn, in_flow)


def move_step(step_id: int, position: int, db_path=None, in_flow: int | None = None) -> dict:
    """Put a step at `position` (0-based, clamped) in its flow's order."""
    _assert_positive_id(step_id, "step_id")
    if not isinstance(position, int) or isinstance(position, bool):
        raise ValueError("position must be an integer")

    def fn(conn):
        flow_id = _step_flow(conn, step_id)
        ids = [r["id"] for r in conn.execute("SELECT id FROM flow_steps WHERE flow_id = ? ORDER BY position, id", (flow_id,))]
        ids.remove(step_id)
        ids.insert(max(0, min(position, len(ids))), step_id)
        conn.executemany("UPDATE flow_steps SET position = ? WHERE id = ?", [(i, s) for i, s in enumerate(ids)])
        return flow_id

    return _run(db_path, fn, in_flow)

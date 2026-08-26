"""cli/cmd_start.py — `drift start`: session brief."""

import argparse

from drift.db import deltas as deltas_db
from drift.db import entities as entities_db

_ENTITY_TYPES = ("screen", "component", "flow")


def cmd_start(_args: argparse.Namespace) -> dict:
    by_type = {t: entities_db.list_entities(t) for t in _ENTITY_TYPES}

    needs_review = [(t, item) for t in _ENTITY_TYPES for item in by_type[t] if item.get("needs_review")]
    hypotheses = [(t, item) for t in _ENTITY_TYPES for item in by_type[t] if (item.get("hypothesis") or "").strip()]
    open_items = [(t, item) for t in _ENTITY_TYPES for item in by_type[t] if not item.get("variants")]
    rejections = deltas_db.list_recent_outcome_deltas("rejected", days=7, limit=5)
    approvals = deltas_db.list_recent_outcome_deltas("accepted", days=7, limit=5)

    result = {
        "needs_review": needs_review, "hypotheses": hypotheses, "open_items": open_items,
        "rejections": rejections, "approvals": approvals,
    }
    data = {
        "needs_review": [item for _, item in needs_review],
        "hypotheses": [item for _, item in hypotheses],
        "open_items": [item for _, item in open_items],
        "rejections": rejections, "approvals": approvals,
    }
    return {"kind": "start", **result, "data": data}

"""
db/quality.py — file_signatures: the incremental scan cache.
"""

import json

from drift import clock
from drift.db import get_db, row_to_dict

# ---------------------------------------------------------------------------
# file_signatures — incremental scan cache
# ---------------------------------------------------------------------------

def get_file_signature(file: str, db_path=None) -> dict | None:
    """Return the cached (mtime, size, signature, shingles) for a file, or None."""
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM file_signatures WHERE file = ?", (file,)).fetchone()
    conn.close()
    return row_to_dict(row) if row else None


def upsert_file_signature(file: str, mtime: float, size: int, structural_sig: str,
                           shingles: list[str], db_path=None) -> None:
    """Write or replace the scan cache row for a file."""
    assert file and file.strip(), "file must not be empty"
    assert isinstance(shingles, list), f"shingles must be a list: {shingles!r}"

    conn = get_db(db_path)
    conn.execute(
        """
        INSERT INTO file_signatures (file, mtime, size, structural_sig, shingles, scanned_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(file) DO UPDATE SET
            mtime = excluded.mtime, size = excluded.size, structural_sig = excluded.structural_sig,
            shingles = excluded.shingles, scanned_at = excluded.scanned_at
        """,
        (file, mtime, size, structural_sig, json.dumps(shingles), clock.now()),
    )
    conn.commit()
    conn.close()

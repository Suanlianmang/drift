"""
db/quality.py — file_signatures: the incremental scan cache.
"""

from drift import clock
from drift.db import get_db, row_to_dict

# ---------------------------------------------------------------------------
# file_signatures — incremental scan cache
# ---------------------------------------------------------------------------

def get_file_signature(file: str, db_path=None) -> dict | None:
    """Return the cached (mtime, size) row for a file, or None."""
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    row = conn.execute("SELECT * FROM file_signatures WHERE file = ?", (file,)).fetchone()
    conn.close()
    return row_to_dict(row) if row else None


def upsert_file_signature(file: str, mtime: float, size: int, db_path=None) -> None:
    """Write or replace the scan cache row for a file."""
    assert file and file.strip(), "file must not be empty"
    conn = get_db(db_path)
    conn.execute(
        """
        INSERT INTO file_signatures (file, mtime, size, scanned_at) VALUES (?, ?, ?, ?)
        ON CONFLICT(file) DO UPDATE SET
            mtime = excluded.mtime, size = excluded.size, scanned_at = excluded.scanned_at
        """,
        (file, mtime, size, clock.now()),
    )
    conn.commit()
    conn.close()

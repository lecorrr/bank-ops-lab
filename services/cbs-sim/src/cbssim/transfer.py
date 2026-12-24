"""The ledger as one file, for a backup and back. Both work while the simulator goes on."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

_FORMAT = b"SQLite format 3\x00"


class NotALedgerError(Exception):
    """What is to be loaded is something else."""


def dump(database: Path) -> bytes:
    """Everything that the ledger holds at this moment, what is still in its write-ahead log included."""
    with closing(sqlite3.connect(database)) as ledger, closing(sqlite3.connect(":memory:")) as copy:
        ledger.backup(copy)
        content = bytearray(copy.serialize())
    # These two say that there is a write-ahead log beside the file, and nobody could open it without one.
    content[18:20] = b"\x01\x01"
    return bytes(content)


def load(database: Path, content: bytes) -> None:
    """Replaces what the ledger holds with what dump() has returned."""
    if not content.startswith(_FORMAT):
        raise NotALedgerError("this is no SQLite database")
    with closing(sqlite3.connect(":memory:")) as copy, closing(sqlite3.connect(database)) as ledger:
        copy.deserialize(content)
        try:
            (accounts,) = copy.execute("SELECT COUNT(*) FROM accounts").fetchone()
        except sqlite3.DatabaseError as e:
            raise NotALedgerError(f"this database is no ledger: {e}") from e
        if not accounts:
            raise NotALedgerError("this ledger has no accounts")
        copy.backup(ledger)

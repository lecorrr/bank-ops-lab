"""The weekly proof that the backups are worth something: one is restored, up to a moment that has just
passed, and has to hold what the running database held then."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from bobackup import compare
from bobackup.copy import Copy
from bobackup.errors import BackupError
from bobackup.oracle import Instance

# Oracle's image brings a database of its own, which nobody uses.
_DATABASES = """
SELECT c.name
  FROM v$containers c
  JOIN cdb_users u ON u.con_id = c.con_id
 WHERE u.username = 'BO_OWNER'
 ORDER BY c.name"""
_NOW = "SELECT TO_CHAR(current_scn) FROM v$database"


@dataclass(frozen=True)
class Proof:
    seconds: int
    #: Rows of Business Online in each pluggable database.
    rows: dict[str, int] = field(default_factory=dict)


def prove(oracle: Instance, copy: Copy, image: str, clock: Callable[[], float] = time.monotonic) -> Proof:
    """Raises BackupError when the backup cannot be restored, or is not what it should be."""
    pdbs = [name for (name,) in oracle.rows(_DATABASES)]
    if not pdbs:
        raise BackupError("no open database has Business Online")
    (now,) = oracle.row(_NOW)
    # RMAN stops before the moment that it is given.
    expected = {pdb: compare.contents(oracle, pdb, int(now) - 1) for pdb in pdbs}
    # What the archiver has not taken yet is in no backup.
    oracle.sql("ALTER SYSTEM ARCHIVE LOG CURRENT;")

    began = clock()
    copy.create(image)
    copy.restore(f"SCN {now}")
    seconds = round(clock() - began)

    wrong = [
        f"{pdb}: {difference}"
        for pdb in pdbs
        for difference in compare.differences(expected[pdb], compare.contents(copy.instance, pdb))
    ]
    if wrong:
        raise BackupError(f"the restored database is another one: {'; '.join(wrong)}")
    return Proof(seconds, {pdb: sum(rows for rows, _ in expected[pdb].values()) for pdb in pdbs})

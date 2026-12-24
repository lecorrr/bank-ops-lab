"""The history of the payments, which the back office shows: every change of a status, with who made it, when
and why. How much of it there is, and a way to lose it and to put it back."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from bobackup.copy import NAME as RESTORED
from bobackup.copy import Copy
from bobackup.errors import BackupError
from bobackup.nightly import hours_since
from bobackup.oracle import Instance
from bobackup.podman import Podman
from bobackup.rows import put_in, take_out

from bodrill.errors import DrillError

TABLE = "DOCUMENT_HISTORY"
_ENTRIES = f"""
SELECT TO_CHAR(COUNT(*)), TO_CHAR(NVL(MAX(id), 0)), TO_CHAR(NVL(SUM(ORA_HASH(
       id || '|' || document_id || '|' || from_status || '|' || to_status || '|' || actor || '|' || reason
       || '|' || TO_CHAR(SYS_EXTRACT_UTC(changed_at), 'YYYYMMDDHH24MISSFF'))), 0))
  FROM bo_owner.{TABLE}"""


@dataclass(frozen=True)
class Entries:
    rows: int
    #: The number of the newest one.
    last: int
    digest: int


class History:
    def __init__(self, podman: Podman, pdb: str) -> None:
        self._podman = podman
        self._pdb = pdb
        self._oracle = Instance(podman, "oracle")

    def has_a_backup(self) -> bool:
        with _told():
            return hours_since(self._oracle) is not None

    def entries(self, until: int | None = None) -> Entries:
        """All of them, or those up to a number."""
        older = "" if until is None else f"\n WHERE id <= {until}"
        with _told():
            rows, last, digest = self._oracle.row(_ENTRIES + older, self._pdb)
        return Entries(int(rows), int(last), int(digest))

    def save(self, path: Path) -> None:
        with _told():
            take_out(self._podman, self._oracle, self._pdb, TABLE, path)

    def lose(self) -> None:
        with _told():
            self._oracle.sql(f"TRUNCATE TABLE bo_owner.{TABLE};", self._pdb)

    def put_back(self, path: Path) -> None:
        """Whatever is missing. What is there stays."""
        with _told():
            put_in(self._podman, self._oracle, self._pdb, TABLE, path)

    def remove_copy(self) -> bool:
        """Ends the restored copy that somebody has looked into, if it still runs."""
        found = self._podman.runs(RESTORED)
        if found:
            Copy(self._podman).remove()
        return found


@contextmanager
def _told() -> Iterator[None]:
    try:
        yield
    except BackupError as e:
        raise DrillError(str(e)) from e

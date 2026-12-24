"""The backup itself: RMAN's full backup of the database with the archived logs that belong to it, and a copy
of each core banking simulator's ledger, which is not in Oracle."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bobackup.errors import BackupError
from bobackup.oracle import Instance

KEEP = timedelta(days=7)
_NEVER = "never"

# Compressed, and with a look at the contents of every block on the way. Every run makes the settings, so this
# is the only place for them. Nothing is deleted here: once the backup area is full, Oracle itself takes the
# room of what nobody needs any more to get back to any moment of the last week.
_BACK_UP = f"""
CONFIGURE RETENTION POLICY TO RECOVERY WINDOW OF {KEEP.days} DAYS;
CONFIGURE CONTROLFILE AUTOBACKUP ON;
CONFIGURE DEVICE TYPE DISK BACKUP TYPE TO COMPRESSED BACKUPSET;
CONFIGURE ARCHIVELOG DELETION POLICY TO BACKED UP 1 TIMES TO DISK;
BACKUP CHECK LOGICAL DATABASE PLUS ARCHIVELOG NOT BACKED UP 1 TIMES;
"""
_LAST = """
SELECT status, TO_CHAR(ROUND(elapsed_seconds)), TO_CHAR(input_bytes), TO_CHAR(output_bytes)
  FROM v$rman_backup_job_details
 ORDER BY session_key DESC
 FETCH FIRST 1 ROW ONLY"""
_HOURS_SINCE = """
SELECT NVL(TO_CHAR(ROUND((SYSDATE - MAX(end_time)) * 24)), 'never')
  FROM v$rman_backup_job_details
 WHERE input_type = 'DB FULL' AND status LIKE 'COMPLETED%'"""

# With a full backup and every log since, any moment after the backup's end can be had again. Oracle promises
# that for as long as it has to keep backups, even if there are older ones. Its history has those that are
# gone as well, so this asks for one whose files are still there. It begins anew with a restore.
_GOES_BACK_TO = f"""
SELECT NVL(TO_CHAR(GREATEST(MIN(j.end_time), SYSDATE - {KEEP.days}), 'YYYY-MM-DD HH24:MI:SS'), 'never')
  FROM v$rman_backup_job_details j
 WHERE j.input_type = 'DB FULL' AND j.status LIKE 'COMPLETED%'
   AND j.end_time > (SELECT resetlogs_time FROM v$database)
   AND j.end_time >= (SELECT MIN(p.completion_time)
                        FROM v$backup_piece p
                        JOIN v$backup_set s ON s.set_stamp = p.set_stamp AND s.set_count = p.set_count
                       WHERE p.status = 'A' AND s.backup_type = 'D'
                         AND s.controlfile_included = 'NO')"""  # noqa: S608 (the number is our own)


@dataclass(frozen=True)
class Backup:
    seconds: int
    read_bytes: int
    written_bytes: int


def hours_since(oracle: Instance) -> int | None:
    """How old the newest complete backup is, or None when there is none."""
    (hours,) = oracle.row(_HOURS_SINCE)
    return None if hours == _NEVER else int(hours)


def goes_back_to(oracle: Instance) -> datetime | None:
    (moment,) = oracle.row(_GOES_BACK_TO)
    if moment == _NEVER:
        return None
    return datetime.strptime(moment, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def back_up(oracle: Instance) -> Backup:
    oracle.rman(_BACK_UP)
    status, seconds, read, written = oracle.row(_LAST)
    if not status.startswith("COMPLETED"):
        raise BackupError(f"RMAN reports the backup as {status}")
    return Backup(int(seconds), int(read), int(written))


def back_up_ledgers(
    simulators: list[str], directory: Path, now: datetime, copy: Callable[[str, Path], None]
) -> list[Path]:
    """Copies the ledger of each simulator into the directory, and drops the copies that are too old."""
    made = []
    for simulator in simulators:
        path = directory / f"{simulator}-{now:%Y%m%d-%H%M}.db"
        copy(simulator, path)
        made.append(path)
        kept = sorted(directory.glob(f"{simulator}-*.db"))
        for old in kept:
            if datetime.fromtimestamp(old.stat().st_mtime, tz=now.tzinfo) < now - KEEP:
                old.unlink()
    return made

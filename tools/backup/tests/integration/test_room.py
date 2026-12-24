"""What happens once the backup area is full, as bo-backup deletes nothing itself and counts on Oracle for it.
And what happens when somebody does delete something there."""

from __future__ import annotations

import re

import pytest

from bobackup.cli import REPO
from bobackup.errors import OracleError

from .conftest import PDB, Lab

BACK_UP = f"BACKUP AS COMPRESSED BACKUPSET PLUGGABLE DATABASE {PDB};"


@pytest.fixture(autouse=True)
def room_enough(lab: Lab) -> None:
    lab.oracle.sql("ALTER SYSTEM SET db_recovery_file_dest_size = 20G;")


def _files(lab: Lab) -> set[str]:
    return set(lab.oracle.shell("find /opt/oracle/backup/FREE -name '*_nnndf_*.bkp'").split())


def _room(lab: Lab) -> tuple[int, int]:
    """How much is used, and how much of that Oracle would give away."""
    query = "SELECT TO_CHAR(space_used), TO_CHAR(space_reclaimable) FROM v$recovery_file_dest"
    used, reclaimable = lab.oracle.row(query)
    return int(used), int(reclaimable)


def test_a_new_backup_takes_the_room_of_one_that_nobody_needs(lab: Lab) -> None:
    lab.oracle.rman("CONFIGURE RETENTION POLICY TO REDUNDANCY 1;")
    lab.oracle.rman(BACK_UP)
    first = _files(lab)
    lab.oracle.rman(BACK_UP)
    second = _files(lab) - first
    used, reclaimable = _room(lab)
    assert reclaimable > 0

    # A backup takes more than 32 MB.
    lab.oracle.sql(f"ALTER SYSTEM SET db_recovery_file_dest_size = {used + 2**25};")
    lab.oracle.rman(BACK_UP)

    left = _files(lab)
    assert not first & left
    assert left - second


def test_a_log_that_somebody_has_deleted_stops_the_backups_until_rman_knows(lab: Lab) -> None:
    lab.backups.run()
    lab.oracle.sql("ALTER SYSTEM SWITCH LOGFILE;\nALTER SYSTEM ARCHIVE LOG CURRENT;")
    lab.oracle.shell("ls -t /opt/oracle/backup/FREE/archivelog/*/*.arc | head -n 1 | xargs rm")
    with pytest.raises(OracleError, match="RMAN-06059"):
        lab.backups.run()

    (command,) = re.findall(
        r"rman target / <<< '(CROSSCHECK .*)'", (REPO / "docs/runbooks/backups.md").read_text()
    )
    lab.oracle.rman(command)

    lab.backups.run()

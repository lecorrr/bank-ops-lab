"""The whole database back, in the place of the one that is there."""

from __future__ import annotations

from dataclasses import dataclass

from bobackup.copy import BACKUPS, NEWEST_CONTROL_FILE, look_at, open_databases
from bobackup.errors import BackupError, OracleError
from bobackup.oracle import Instance

#: Where the backups of the database go that another takes the place of, until that has a backup of its own.
REPLACED = f"{BACKUPS}/replaced"
# When both labs come from the same image of Oracle, their databases have the same identity, and RMAN would
# take the logs of the one for those of the other.
_MAKE_WAY = f"""
rm -rf {REPLACED} && mkdir {REPLACED} && rm -f /opt/oracle/oradata/FREE/redo*.log
if [ -d {BACKUPS}/FREE ]; then mv {BACKUPS}/FREE {REPLACED}/; fi"""
# The last log that an exported backup has. The database is not open yet, so only the control file can say it.
_LAST_LOG = """
SELECT TO_CHAR(MAX(sequence#))
  FROM v$backup_redolog
 WHERE resetlogs_change# = (SELECT resetlogs_change# FROM v$database)"""
# RMAN asks for one log after another, and the first that nobody has ends the recovery with this error. The
# database is then as far as it gets.
_NO_MORE_LOGS = "RMAN-06054"


@dataclass(frozen=True)
class Source:
    """A directory in Oracle's container, and the backup of the control file to begin with."""

    directory: str
    control_file: str
    #: Made on another machine. The logs that Oracle was writing there are not here, and those that are here
    #: belong to another database.
    from_elsewhere: bool = False


def backup_area(oracle: Instance) -> Source:
    newest = oracle.shell(NEWEST_CONTROL_FILE).strip()
    if not newest:
        raise BackupError("the backup area is empty")
    return Source(BACKUPS, newest)


def restore(oracle: Instance, source: Source, password: str) -> None:
    """As far as the logs go. The passwords of SYS and SYSTEM come with the backup, and are set to the one
    that the lab has now."""
    oracle.sql("STARTUP FORCE NOMOUNT")
    if source.from_elsewhere:
        oracle.shell(_MAKE_WAY)
    oracle.rman(f"RESTORE CONTROLFILE FROM '{source.control_file}';\nALTER DATABASE MOUNT;")
    look_at(oracle, source.directory)
    if source.from_elsewhere:
        (last,) = oracle.row(_LAST_LOG)
        until = f"SEQUENCE {int(last) + 1} THREAD 1"
        oracle.rman(f"RUN {{\n  SET UNTIL {until};\n  RESTORE DATABASE;\n  RECOVER DATABASE;\n}}")
    else:
        oracle.rman("RESTORE DATABASE;")
        try:
            oracle.rman("RECOVER DATABASE;")
        except OracleError as e:
            if _NO_MORE_LOGS not in str(e):
                raise
    open_databases(oracle)
    oracle.sql(f'ALTER USER sys IDENTIFIED BY "{password}";\nALTER USER system IDENTIFIED BY "{password}";')

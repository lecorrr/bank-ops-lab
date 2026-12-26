"""A copy of the database as it was at some moment, made from nothing but the backup area, in a container of
its own. The copy can only read the backups and is alone in its network, so nothing that happens to it reaches
the lab."""

from __future__ import annotations

import re

from bobackup.errors import BackupError
from bobackup.oracle import Instance
from bobackup.podman import Podman

NAME = "oracle-restored"
#: Where every container of Oracle in the lab finds the backup area.
BACKUPS = "/opt/oracle/backup"
_BACKUPS_VOLUME = "bankops-oracle-backup"
_DATA = "/opt/oracle/oradata"
_DATA_VOLUME = "bankops-oracle-restored"
_NETWORK = "bankops-restored"

# The copy runs with the parameters of the database, which are in the backup, and with these instead of its
# own. It is for one person or one check. What the jobs in the database have done is not done again in a copy
# of it. And it can read the backup area, but not write there.
_INSTEAD = {
    "archive_lag_target": None,
    "control_files": f"'{_DATA}/control.ctl'",
    "db_recovery_file_dest": None,
    "db_recovery_file_dest_size": None,
    "job_queue_processes": "0",
    "log_archive_dest_1": f"'LOCATION={_DATA}/archived'",
    "pga_aggregate_target": "300M",
    "sga_target": "1200M",
}

# RMAN backs the control file and the parameters up by itself after everything it does. The newest of these
# knows every backup that there is.
NEWEST_CONTROL_FILE = f"ls -t {BACKUPS}/FREE/autobackup/*/*.bkp | head -n 1"
_DIRECTORIES = """
SELECT DISTINCT SUBSTR(name, 1, INSTR(name, '/', -1) - 1)
  FROM (SELECT name FROM v$datafile
         UNION ALL SELECT name FROM v$tempfile
         UNION ALL SELECT member FROM v$logfile)"""
_CLOSED = "SELECT name FROM v$pdbs WHERE open_mode = 'MOUNTED' ORDER BY name"
_OPEN = "SELECT name FROM v$pdbs WHERE open_mode = 'READ WRITE' ORDER BY name"
_TEMPORARY_FILES = "SELECT name FROM v$tempfile"
# Oracle looks into the header of each file for this, and has an error for one that it cannot use.
_USABLE_TEMPORARY_FILES = "SELECT file_name FROM dba_temp_files"


class Copy:
    def __init__(self, podman: Podman) -> None:
        self._podman = podman
        self.instance = Instance(podman, NAME)

    def create(self, image: str) -> None:
        """An empty container of the image. One that is left from before goes first."""
        self.remove()
        self._podman.call("volume", "create", _DATA_VOLUME)
        # Oracle does not start without an address, so it gets a network, but one that leads nowhere.
        self._podman.call("network", "create", "--internal", _NETWORK)
        self._podman.call(
            *("run", "--detach", "--name", NAME, "--network", _NETWORK, "--memory", "3g"),
            *("--volume", f"{_BACKUPS_VOLUME}:{BACKUPS}:ro", "--volume", f"{_DATA_VOLUME}:{_DATA}"),
            *("--entrypoint", "sleep", image, "infinity"),
        )

    def remove(self) -> None:
        self._podman.remove(NAME, _DATA_VOLUME)
        self._podman.remove_network(_NETWORK)

    def restore(self, until: str) -> None:
        """Restores the database into the container and opens it. until is what RMAN takes after SET UNTIL."""
        copy = self.instance
        backup = copy.shell(NEWEST_CONTROL_FILE).strip()
        if not backup:
            raise BackupError("there is no backup yet: make backup")
        copy.shell(f"mkdir -p {_DATA}/archived")
        # RMAN needs an instance to restore the parameters into, and the image has some for its own database.
        copy.sql("STARTUP NOMOUNT")
        copy.rman(f"RESTORE SPFILE TO PFILE '{_DATA}/backup.ora' FROM '{backup}';")
        copy.sql("SHUTDOWN ABORT")
        copy.write(f"{_DATA}/copy.ora", parameters(copy.shell(f"cat {_DATA}/backup.ora")))
        copy.sql(f"STARTUP NOMOUNT PFILE='{_DATA}/copy.ora'")
        copy.rman(f"RESTORE CONTROLFILE FROM '{backup}';\nALTER DATABASE MOUNT;")
        copy.shell("mkdir -p " + " ".join(directory for (directory,) in copy.rows(_DIRECTORIES)))
        look_at(copy, BACKUPS)
        copy.rman(f"RUN {{\n  SET UNTIL {until};\n  RESTORE DATABASE;\n  RECOVER DATABASE;\n}}")
        open_databases(copy)


def parameters(backup: str) -> str:
    """The parameter file of the copy, from the one that the backup has."""
    kept = {}
    for line in backup.splitlines():
        parameter = re.match(r"[\w*]+\.(\w+)=", line)
        # Two underscores are sizes that Oracle has found out for itself, and with more memory.
        if parameter and not parameter[1].startswith("__"):
            kept[parameter[1].lower()] = line
    if "compatible" not in kept:
        raise BackupError(f"the backup has no parameters of a database: {backup[:200]}")
    for name, value in _INSTEAD.items():
        kept.pop(name, None)
        if value is not None:
            kept[name] = f"*.{name}={value}"
    return "\n".join(kept.values()) + "\n"


def look_at(instance: Instance, directory: str) -> None:
    """Tells RMAN what a directory has. A control file from a backup knows nothing of what came after it, and
    may know files that have gone since: a restore passes those over once RMAN has missed them."""
    instance.rman(
        f"CATALOG START WITH '{directory}/' NOPROMPT;\nCROSSCHECK BACKUP;\nCROSSCHECK ARCHIVELOG ALL;"
    )


def open_databases(restored: Instance) -> None:
    """Opens a database that has been recovered up to some moment. Its history goes on from there."""
    # No backup has the temporary files. Oracle makes the ones that are missing when it opens, but leaves one
    # that is there, even if it belongs to the database that was here before. It cannot use that, and every
    # large sort and every long text then fails with ORA-01187.
    restored.shell("rm -f " + " ".join(name for (name,) in restored.rows(_TEMPORARY_FILES)))
    restored.sql("ALTER DATABASE OPEN RESETLOGS;")
    for (pdb,) in restored.rows(_CLOSED):
        restored.sql(f"ALTER PLUGGABLE DATABASE {pdb} OPEN;")
    opened: list[str | None] = [None, *(name for (name,) in restored.rows(_OPEN))]
    for container in opened:
        if not restored.rows(_USABLE_TEMPORARY_FILES, container):
            raise BackupError(f"{container or 'the root'} has no temporary file after the restore")

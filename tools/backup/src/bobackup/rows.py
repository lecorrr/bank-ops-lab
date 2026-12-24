"""The rows of one table out of a database and into another, through a file on the desktop. Rows that are
there already stay as they are, so nothing that has happened since is lost."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from bobackup.errors import BackupError, OracleError
from bobackup.oracle import Instance
from bobackup.podman import Podman

_DIRECTORY = "/opt/oracle/oradata/rows"
_TABLES = "SELECT table_name FROM dba_tables WHERE owner = 'BO_OWNER' ORDER BY table_name"
_COMMON = """\
userid="/ as sysdba"
directory=BANKOPS_ROWS
dumpfile=rows.dmp
content=data_only
"""
_KEEP_WHAT_IS_THERE = """\
table_exists_action=append
data_options=skip_constraint_errors
"""
# Data Pump ends with 5 when it is done and has left out something, here the rows that are there already.
_DONE = {0, 5}


def bring_back(podman: Podman, oracle: Instance, copy: Instance, pdb: str, table: str) -> tuple[int, int]:
    """Returns how many rows the table had before and has now."""
    table = table.upper()
    if [table] not in copy.rows(_TABLES, pdb):
        raise BackupError(f"the restored {pdb} has no table {table} of Business Online")
    before = _count(oracle, pdb, table)
    with tempfile.TemporaryDirectory() as directory:
        dump = Path(directory) / "rows.dmp"
        take_out(podman, copy, pdb, table, dump)
        put_in(podman, oracle, pdb, table, dump)
    return before, _count(oracle, pdb, table)


def take_out(podman: Podman, instance: Instance, pdb: str, table: str, dump: Path) -> None:
    _prepare(instance, pdb)
    _data_pump(podman, instance, pdb, "expdp", f"{_COMMON}tables=BO_OWNER.{table}\nlogfile=rows.exp\n")
    podman.save(instance.container, ["cat", f"{_DIRECTORY}/rows.dmp"], dump)
    _clean_up(instance)


def put_in(podman: Podman, instance: Instance, pdb: str, table: str, dump: Path) -> None:
    _prepare(instance, pdb)
    podman.load(instance.container, ["sh", "-c", f"cat > {_DIRECTORY}/rows.dmp"], dump)
    parameters = f"{_COMMON}tables=BO_OWNER.{table}\nlogfile=rows.imp\n{_KEEP_WHAT_IS_THERE}"
    _data_pump(podman, instance, pdb, "impdp", parameters)
    _clean_up(instance)


def _prepare(instance: Instance, pdb: str) -> None:
    _clean_up(instance)
    instance.shell(f"mkdir -p {_DIRECTORY}")
    instance.sql(f"CREATE OR REPLACE DIRECTORY bankops_rows AS '{_DIRECTORY}';", pdb)


def _clean_up(instance: Instance) -> None:
    instance.shell(f"rm -rf {_DIRECTORY}")


def _count(instance: Instance, pdb: str, table: str) -> int:
    (rows,) = instance.row(f"SELECT TO_CHAR(COUNT(*)) FROM BO_OWNER.{table}", pdb)  # noqa: S608
    return int(rows)


def _data_pump(podman: Podman, instance: Instance, pdb: str, tool: str, parameters: str) -> None:
    instance.write(f"{_DIRECTORY}/rows.par", parameters)
    done = podman.exec(
        instance.container, [tool, f"parfile={_DIRECTORY}/rows.par"], env={"ORACLE_PDB_SID": pdb}
    )
    if done.code not in _DONE:
        lines = re.findall(r"^(?:ORA|UDE|UDI|LRM)-\d+.*$", done.out + done.err, re.M)
        raise OracleError(f"{tool}: {' '.join(lines) or f'exit {done.code}'}")

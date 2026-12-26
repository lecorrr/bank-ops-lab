"""The whole database back, after its files are gone."""

from __future__ import annotations

import re

import pytest

from bobackup import compare
from bobackup.cli import REPO
from bobackup.errors import OracleError

from .conftest import ORACLE_IMAGE, PDB, Lab

RUNBOOK = REPO / "docs/runbooks/missing-statement.md"


@pytest.fixture(scope="module")
def made_by() -> str:
    """The lab had this one before it had backups, and the databases of such a lab are still there."""
    return f"{ORACLE_IMAGE}-slim"


def test_nothing_is_lost_when_the_files_of_a_database_are_gone(lab: Lab) -> None:
    lab.pay("before the backup", 200)
    lab.backups.run()
    lab.pay("after the backup", 100)
    held = compare.contents(lab.oracle, PDB)
    lab.oracle.sql("SHUTDOWN ABORT")
    lab.oracle.shell(f"rm /opt/oracle/oradata/FREE/{PDB}/*.dbf")

    lab.backups.restore(None)

    # The last of it was in no archived log yet, only in the one that Oracle was writing.
    assert compare.contents(lab.oracle, PDB) == held
    lab.pay("after the restore", 5)
    lab.write_temporary_data()
    assert lab.count("documents") == 305


def test_the_runbook_replaces_a_temporary_file_that_oracle_cannot_use(lab: Lab) -> None:
    (of_the_root,) = lab.oracle.row("SELECT name FROM v$tempfile WHERE con_id = 1")
    (name,) = lab.oracle.row("SELECT name FROM v$tempfile", PDB)
    lab.oracle.sql("SHUTDOWN IMMEDIATE")
    lab.oracle.shell(f"cp {of_the_root} {name}")
    lab.oracle.sql("STARTUP")
    lab.wait_for(lambda: lab.podman.exec("oracle", ["healthcheck.sh", PDB]).code == 0)
    with pytest.raises(OracleError, match="ORA-01187"):
        lab.write_temporary_data()

    repair = re.search(r"^```sql\n(ALTER DATABASE TEMPFILE .*?)^```", RUNBOOK.read_text(), re.M | re.S)
    assert repair
    lab.oracle.sql(re.sub(r"'/opt/[^']+'", f"'{name}'", repair[1]), PDB)

    lab.write_temporary_data()

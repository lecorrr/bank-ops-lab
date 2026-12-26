"""The whole database back, after its files are gone."""

from __future__ import annotations

import pytest

from bobackup import compare

from .conftest import ORACLE_IMAGE, PDB, Lab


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

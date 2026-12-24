from __future__ import annotations

import pytest

from bobackup.errors import OracleError
from bobackup.oracle import Instance
from bobackup.podman import Done

from .fakes import FakePodman


def test_rows_come_as_text_and_may_hold_commas(podman: FakePodman) -> None:
    podman.on("oracle", "FROM clients", '"40000001","ТОВ «Зерно, хліб»"\n\n"40000002",')
    rows = Instance(podman, "oracle").rows("SELECT code, name FROM clients", "BOPROD")

    assert rows == [["40000001", "ТОВ «Зерно, хліб»"], ["40000002", ""]]
    assert podman.calls[-1][3:5] == ["--env", "ORACLE_PDB_SID=BOPROD"]


def test_an_error_of_sql_plus_ends_with_its_messages(podman: FakePodman) -> None:
    printed = (
        "SELECT 1 FROM nothing\n              *\nERROR at line 1:\nORA-00942: table or view does not exist\n"
    )
    podman.on("oracle", "FROM nothing", Done(1, printed))
    with pytest.raises(OracleError, match=r"^SQL\*Plus: ORA-00942: table or view does not exist$"):
        Instance(podman, "oracle").sql("SELECT 1 FROM nothing;")


def test_rman_has_failed_when_it_says_so_whatever_its_exit_code(podman: FakePodman) -> None:
    printed = """
RMAN-00571: ===========================================================
RMAN-00569: =============== ERROR MESSAGE STACK FOLLOWS ===============
RMAN-00571: ===========================================================
RMAN-03002: failure of backup command at 12/24/2026 21:00:00
RMAN-06059: expected archived log not found, loss of archived log compromises recoverability
"""
    podman.on("oracle", "BACKUP", Done(0, printed))
    with pytest.raises(OracleError) as failed:
        Instance(podman, "oracle").rman("BACKUP DATABASE;")
    assert str(failed.value).startswith("RMAN: RMAN-03002: failure of backup command")
    assert "RMAN-06059" in str(failed.value)
    assert "RMAN-00571" not in str(failed.value)


def test_a_warning_of_rman_is_no_error(podman: FakePodman) -> None:
    podman.on("oracle", "DELETE", "RMAN-08138: warning: archived log not deleted - must create more backups")
    assert "RMAN-08138" in Instance(podman, "oracle").rman("DELETE NOPROMPT OBSOLETE;")


def test_an_answer_that_is_not_one_row_names_the_question(podman: FakePodman) -> None:
    podman.on("oracle", "FROM v\\$database", "")
    with pytest.raises(OracleError, match=r"^0 rows instead of one for SELECT dbid FROM v\$database$"):
        Instance(podman, "oracle").row("SELECT dbid\n  FROM v$database")

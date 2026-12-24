"""What the timers do, and how rows come back that somebody has removed by mistake."""

from __future__ import annotations

import time
from datetime import UTC, datetime

from bobackup import compare
from bobackup.cli import REPO
from bobackup.records import Trials

from .conftest import PDB, Lab

ZABBIX_QUERY = REPO / "infra/ansible/roles/oracle_checks/files/backups.sql"


def zabbix_sees(lab: Lab) -> list[str]:
    """The answer to Zabbix's query, asked as its own user: age, newest, used percent, archiver, up."""
    login = 'CONNECT c##zabbix_mon/"It-zabbix-1"@//localhost:1521/FREE\n'
    query = ZABBIX_QUERY.read_text().strip()
    printed = lab.oracle.sql(
        f"{login}SET MARKUP CSV ON QUOTE OFF\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n{query};"
    )
    return printed.strip().split(",")


def test_every_change_goes_into_the_logs_that_are_archived(lab: Lab) -> None:
    assert lab.oracle.row("SELECT log_mode, force_logging FROM v$database") == ["ARCHIVELOG", "YES"]


def test_zabbix_sees_that_there_is_no_backup_yet(lab: Lab) -> None:
    lab.oracle.sql(
        "DEFINE zabbix_password = 'It-zabbix-1'\n" + (REPO / "db/admin/monitoring_user.sql").read_text()
    )
    age, newest, *_ = zabbix_sees(lab)
    assert (int(age) < 600, newest) == (True, "NONE")


def test_a_backup_is_made_once_a_day(lab: Lab) -> None:
    lab.pay("before the backup", 200)
    lab.backups.run()
    lab.backups.run(older_than=20)
    lab.backups.list()
    assert "The last backup is 0 h old." in lab.said


def test_zabbix_sees_the_backup(lab: Lab) -> None:
    age, newest, used, archiver, up = zabbix_sees(lab)
    assert int(age) < 600 < int(up) + 600
    assert (newest, archiver) == ("COMPLETED", "STARTED")
    assert 0 < int(used) < 50


def test_a_trial_restore_finds_everything(lab: Lab) -> None:
    lab.pay("after the backup", 100)
    lab.backups.try_it()

    (trial,) = Trials(lab.state / "backups/trials").all()
    assert trial.problem is None
    # Client, account, two files, three hundred payments with a history and an event each, and Flyway's own.
    assert trial.rows[PDB] > 900
    assert not lab.podman.runs("oracle-restored")


def test_rows_come_back_that_a_mistake_has_taken_and_new_ones_stay(lab: Lab) -> None:
    before = compare.contents(lab.oracle, PDB)["DOCUMENT_HISTORY"]
    time.sleep(3)
    moment = datetime.now(tz=UTC).replace(microsecond=0)
    time.sleep(3)
    lab.oracle.sql("TRUNCATE TABLE bo_owner.document_history;", PDB)
    lab.pay("after the mistake", 5)

    lab.backups.copy(moment)
    assert compare.contents(lab.backups.copied, PDB)["DOCUMENT_HISTORY"] == before
    lab.backups.rows("prod", "document_history")
    lab.backups.end()

    assert lab.said[-2] == f"document_history on prod: {before[0]} rows are back, {before[0] + 5} in all."
    assert (
        lab.count(
            "documents d", "NOT EXISTS (SELECT 1 FROM bo_owner.document_history h WHERE h.document_id = d.id)"
        )
        == 0
    )
    lab.pay("after the repair", 5)  # the numbers of the rows go on after the largest one
    assert lab.count("document_history") == before[0] + 10

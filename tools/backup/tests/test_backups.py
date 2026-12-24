from __future__ import annotations

import fcntl
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

from bobackup.errors import BackupError
from bobackup.podman import Done
from bobackup.records import Trials

from .conftest import Desk


def trials(desk: Desk) -> Trials:
    return Trials(desk.state / "backups/trials")


def test_a_backup_says_what_it_has_done_and_takes_the_ledgers_along(desk: Desk) -> None:
    desk.backups.run()

    assert desk.said[-1] == "3.0 GB of the database read in 1 min 35 s, 500 MB written."
    ledgers = sorted(path.name for path in (desk.state / "backups/ledgers").iterdir())
    assert ledgers == ["cbs-sim-prod-20261224-2100.db", "cbs-sim-test-20261224-2100.db"]


@pytest.mark.parametrize(("hours", "made"), [("19", False), ("20", True), ("never", True)])
def test_the_timer_makes_one_only_when_the_last_is_old_enough(desk: Desk, hours: str, made: bool) -> None:
    desk.podman.on("oracle", r"MAX\(end_time\)", f'"{hours}"')
    desk.backups.run(older_than=20)
    assert any("BACKUP CHECK LOGICAL DATABASE" in script for script in desk.podman.scripts("oracle")) == made


def test_ledgers_are_kept_for_a_week(desk: Desk) -> None:
    desk.backups.run()
    directory = desk.state / "backups/ledgers"
    old = directory / "cbs-sim-prod-20261216-2100.db"
    old.write_text("old")
    then = (desk.now - timedelta(days=8)).timestamp()
    os.utime(old, (then, then))
    desk.backups.run()
    assert not old.exists()
    assert (directory / "cbs-sim-prod-20261224-2100.db").exists()


def test_a_good_trial_is_recorded_and_told_to_zabbix(desk: Desk) -> None:
    desk.backups.try_it()

    assert "everything was there: BOPROD with 12 rows, BOTEST with 12 rows." in desk.said[-1]
    (trial,) = trials(desk).all()
    assert (trial.problem, trial.rows) == (None, {"BOPROD": 12, "BOTEST": 12})
    sent = f'oracle bankops.restore.problem "none"\noracle bankops.restore.proven {int(desk.now.timestamp())}'
    assert desk.podman.scripts("mon01") == [sent]
    assert "oracle-restored" not in desk.podman.running


def test_a_trial_that_fails_is_recorded_and_leaves_no_copy(desk: Desk) -> None:
    desk.backups.try_it()
    failed = "ERROR MESSAGE STACK FOLLOWS\nRMAN-06023: no backup or copy of datafile 7 found to restore"
    desk.podman.on("oracle-restored", "SET UNTIL", Done(1, failed))
    good = desk.now
    desk.now += timedelta(days=7)

    with pytest.raises(BackupError, match="not worth anything as it is: RMAN: RMAN-06023"):
        desk.backups.try_it()

    assert "oracle-restored" not in desk.podman.running
    assert [bool(trial.problem) for trial in trials(desk).all()] == [False, True]
    sent = desk.podman.scripts("mon01")[-1]
    assert "RMAN-06023" in sent
    assert f"proven {int(good.timestamp())}" in sent


def test_the_timer_tries_once_a_week_and_repeats_what_zabbix_knows(desk: Desk) -> None:
    desk.backups.try_it(older_than=168)
    desk.now += timedelta(hours=167)
    desk.backups.try_it(older_than=168)
    assert len(trials(desk).all()) == 1
    assert len(desk.podman.scripts("mon01")) == 2
    desk.now += timedelta(hours=1)
    desk.backups.try_it(older_than=168)
    assert len(trials(desk).all()) == 2


def test_without_room_the_timer_waits_and_a_person_is_told(desk: Desk) -> None:
    desk.room = Done(1, "Only 1.0 GiB is available.\nmemory 30 GiB in all")
    desk.backups.try_it(older_than=168)
    assert desk.said == ["Not now: Only 1.0 GiB is available."]
    with pytest.raises(BackupError, match=r"Only 1\.0 GiB is available"):
        desk.backups.try_it()
    assert trials(desk).all() == []


def test_zabbix_may_be_away(desk: Desk) -> None:
    desk.podman.on("mon01", ".", Done(1, "", "connection refused"))
    desk.backups.try_it()
    assert "Zabbix does not know about it: connection refused" in desk.said


def test_one_at_a_time(desk: Desk) -> None:
    lock = desk.state / "backups/lock"
    lock.parent.mkdir(parents=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(BackupError, match="another backup or restore is at work"):
            desk.backups.run()


def test_oracle_has_to_run(desk: Desk) -> None:
    desk.podman.running.discard("oracle")
    for command in (desk.backups.run, desk.backups.try_it, desk.backups.list):
        with pytest.raises(BackupError, match="Oracle does not run: make up"):
            command()


def test_a_copy_takes_a_time_of_the_desktops_clock(desk: Desk) -> None:
    desk.backups.copy(desk.now - timedelta(hours=7))

    assert "oracle-restored" in desk.podman.running
    restored = "\n".join(desk.podman.scripts("oracle-restored"))
    assert """SET UNTIL TIME "TO_DATE('2026-12-24 12:00:00', 'YYYY-MM-DD HH24:MI:SS')";""" in restored
    desk.backups.end()
    assert "oracle-restored" not in desk.podman.running


def test_a_copy_that_cannot_be_made_leaves_nothing_behind(desk: Desk) -> None:
    desk.podman.on("oracle-restored", "SET UNTIL", Done(1, "RMAN-06023: no backup found"))
    with pytest.raises(BackupError, match="RMAN-06023"):
        desk.backups.copy(desk.now - timedelta(days=30))
    assert "oracle-restored" not in desk.podman.running
    with pytest.raises(BackupError, match="has not been yet"):
        desk.backups.copy(desk.now + timedelta(minutes=1))


def test_rows_come_from_a_copy_that_runs(desk: Desk) -> None:
    with pytest.raises(BackupError, match="there is no copy"):
        desk.backups.rows("prod", "document_history")
    desk.backups.copy(desk.now - timedelta(hours=1))
    desk.podman.on("oracle-restored", "SELECT table_name", '"DOCUMENT_HISTORY"')
    desk.podman.on("oracle", r"COUNT\(\*\)\) FROM BO_OWNER", '"3"', '"240"')
    desk.backups.rows("prod", "document_history")
    assert desk.said[-1] == "document_history on prod: 237 rows are back, 240 in all."


def test_a_list_says_how_far_back_it_goes(desk: Desk) -> None:
    desk.backups.try_it()
    desk.said.clear()
    desk.backups.list()
    assert desk.said[0] == "Last backup: 30 h ago"
    assert desk.said[1].startswith("Any moment can be restored since 2026-12-18 ")
    assert desk.said[2].endswith("good, restored in 0 s")


def test_a_restore_in_place_keeps_what_is_still_in_the_logs(desk: Desk) -> None:
    desk.podman.on("oracle", r"MAX\(sequence#\)", '"412"')
    desk.backups.restore(None)
    asked = "\n".join(desk.podman.scripts("oracle"))
    assert asked.index("ARCHIVE LOG CURRENT") < asked.index("STARTUP FORCE NOMOUNT")
    assert asked.index("OPEN RESETLOGS") < asked.index("BACKUP CHECK LOGICAL DATABASE")
    assert 'ALTER USER system IDENTIFIED BY "a-password"' in asked


def test_a_broken_database_is_restored_all_the_same(desk: Desk) -> None:
    desk.podman.on("oracle", r"MAX\(sequence#\)", '"412"')
    desk.podman.on("oracle", "ARCHIVE LOG CURRENT", Done(1, "ORA-01034: ORACLE not available"))
    desk.backups.restore(None)
    assert "The newest changes are not in the backup area: SQL*Plus: ORA-01034" in desk.said[0]
    assert "OPEN RESETLOGS" in "\n".join(desk.podman.scripts("oracle"))


def test_an_exported_file_makes_another_lab_this_one(desk: Desk, tmp_path: Path) -> None:
    desk.podman.on("oracle", "v\\$log WHERE", '"400"')
    desk.podman.on("oracle", r"MAX\(sequence#\)", '"402"')
    desk.podman.on("oracle", "^ls /opt/oracle/backup/export", "control.bkp\ndata-1\nlogs-1")
    passphrase, disk = tmp_path / "passphrase", tmp_path / "disk"
    passphrase.write_text("correct horse battery staple")
    disk.mkdir()

    desk.backups.export(disk, passphrase)
    (exported,) = disk.iterdir()
    assert exported.name == "bank-ops-lab-20261224-2100.tar.gpg"
    assert b"in cbs-sim-prod" not in exported.read_bytes()

    desk.podman.asked.clear()
    desk.backups.restore(exported, passphrase)
    asked = "\n".join(desk.podman.scripts("oracle"))
    assert "RESTORE CONTROLFILE FROM '/opt/oracle/backup/export/control.bkp'" in asked
    assert "SET UNTIL SEQUENCE 403 THREAD 1" in asked
    assert "make middleware apps" in desk.said[-1]
    loaded = {content for _, content in desk.podman.loaded}
    assert "cat /opt/oracle/backup/export/data-1 in oracle" in loaded
    assert ("cbs-sim-test", "cbs-sim dump in cbs-sim-test") in desk.podman.loaded
    assert not list((desk.state / "backups").glob("tmp*"))


def test_an_export_that_nobody_can_open_changes_nothing(desk: Desk, tmp_path: Path) -> None:
    file, passphrase = tmp_path / "backup.tar.gpg", tmp_path / "passphrase"
    file.write_text(json.dumps({"no": "archive"}))
    passphrase.write_text("wrong")
    with pytest.raises(BackupError, match=r"cannot be read|has not decrypted"):
        desk.backups.restore(file, passphrase)
    assert not any("STARTUP" in script for script in desk.podman.scripts("oracle"))
    with pytest.raises(BackupError, match="is not a directory"):
        desk.backups.export(tmp_path / "nowhere")

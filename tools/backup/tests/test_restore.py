"""The scripts that a restore consists of, and their order. That Oracle does what they say is for the
integration tests."""

from __future__ import annotations

import pytest

from bobackup import nightly, proof, rows, whole
from bobackup.copy import Copy, parameters
from bobackup.errors import BackupError, OracleError
from bobackup.oracle import Instance
from bobackup.podman import Done

from .fakes import AUTOBACKUP, PARAMETERS, FakePodman


def order(podman: FakePodman, container: str, *marks: str) -> list[int]:
    """Where in the container's scripts each mark comes first."""
    scripts = podman.scripts(container)
    return [next(i for i, script in enumerate(scripts) if mark in script) for mark in marks]


def test_a_copy_is_made_from_nothing_but_the_backup_area(podman: FakePodman) -> None:
    copy = Copy(podman)
    copy.create("oracle-image")
    copy.restore("SCN 5000")

    (created,) = [call for call in podman.calls if call[1] == "run"]
    assert "bankops-restored" in created[created.index("--network") :]
    assert ["podman", "network", "create", "--internal", "bankops-restored"] in podman.calls
    assert "bankops-oracle-backup:/opt/oracle/backup:ro" in created
    steps = order(
        podman,
        "oracle-restored",
        f"RESTORE SPFILE TO PFILE '/opt/oracle/oradata/backup.ora' FROM '{AUTOBACKUP}'",
        "SHUTDOWN ABORT",
        "STARTUP NOMOUNT PFILE='/opt/oracle/oradata/copy.ora'",
        f"RESTORE CONTROLFILE FROM '{AUTOBACKUP}'",
        "mkdir -p /opt/oracle/oradata/FREE /opt/oracle/oradata/FREE/BOPROD",
        "CATALOG START WITH '/opt/oracle/backup/' NOPROMPT;\nCROSSCHECK BACKUP;",
        "SET UNTIL SCN 5000",
        "rm -f /data/temp01.dbf /data/BOPROD/temp01.dbf",
        "ALTER DATABASE OPEN RESETLOGS",
        "ALTER PLUGGABLE DATABASE BOPROD OPEN",
        "dba_temp_files",
    )
    assert steps == sorted(steps)
    assert not podman.scripts("oracle")


def test_the_copy_runs_as_the_database_does_but_for_what_would_do_harm_in_a_copy() -> None:
    written = parameters(PARAMETERS).splitlines()

    assert "*.compatible='23.6.0'" in written
    assert "*._enable_memory_protection_keys=FALSE" in written
    assert "*.job_queue_processes=0" in written
    assert "*.control_files='/opt/oracle/oradata/control.ctl'" in written
    names = [line.partition("=")[0] for line in written]
    assert len(names) == len(set(names))
    assert not [name for name in names if "__" in name or "recovery" in name or "archive_lag" in name]


def test_a_file_without_the_parameters_of_a_database_starts_nothing(podman: FakePodman) -> None:
    podman.on("oracle-restored", r"cat .*backup\.ora", "nothing of use")
    with pytest.raises(BackupError, match="has no parameters of a database: nothing of use"):
        Copy(podman).restore("SCN 5000")
    assert not any("STARTUP NOMOUNT PFILE" in script for script in podman.scripts("oracle-restored"))


def test_without_a_backup_there_is_no_copy(podman: FakePodman) -> None:
    podman.on("oracle-restored", "ls -t", "")
    with pytest.raises(BackupError, match="there is no backup yet"):
        Copy(podman).restore("SCN 5000")


def test_a_proof_compares_with_the_moment_before_the_one_that_ends_the_restore(podman: FakePodman) -> None:
    seconds = iter((100.0, 295.0))
    proven = proof.prove(Instance(podman, "oracle"), Copy(podman), "image", lambda: next(seconds))

    assert proven == proof.Proof(195, {"BOPROD": 12, "BOTEST": 12})
    asked = podman.scripts("oracle")
    assert sum("AS OF SCN 4999" in script for script in asked) == 2
    assert "ALTER SYSTEM ARCHIVE LOG CURRENT" in asked[-1]
    restored = "\n".join(podman.scripts("oracle-restored"))
    assert "SET UNTIL SCN 5000" in restored
    assert "AS OF SCN" not in restored


def test_a_restored_database_that_differs_proves_nothing(podman: FakePodman) -> None:
    podman.on("oracle-restored", "ORA_HASH", '"DOCUMENTS","11","70"', '"DOCUMENTS","12","77"')
    with pytest.raises(BackupError, match=r"another one: BOPROD: DOCUMENTS has 11 rows instead of 12$"):
        proof.prove(Instance(podman, "oracle"), Copy(podman), "image")


def test_the_whole_database_goes_as_far_as_the_logs_do(podman: FakePodman) -> None:
    out_of_logs = "ERROR MESSAGE STACK FOLLOWS\nRMAN-06054: media recovery requesting unknown archived log"
    podman.on("oracle", "^RECOVER DATABASE;$", Done(1, out_of_logs))
    oracle = Instance(podman, "oracle")
    whole.restore(oracle, whole.backup_area(oracle), "a-password")

    steps = order(
        podman,
        "oracle",
        "STARTUP FORCE NOMOUNT",
        "RESTORE CONTROLFILE",
        "CATALOG START WITH '/opt/oracle/backup/' NOPROMPT;\nCROSSCHECK BACKUP;",
        "RESTORE DATABASE;",
        "RECOVER DATABASE;",
        "OPEN RESETLOGS",
        'ALTER USER system IDENTIFIED BY "a-password"',
    )
    assert steps == sorted(steps)
    assert not any("redo" in script for script in podman.scripts("oracle"))


def test_a_recovery_that_fails_opens_nothing(podman: FakePodman) -> None:
    podman.on("oracle", "^RECOVER DATABASE;$", Done(1, "RMAN-06056: could not access datafile 7"))
    oracle = Instance(podman, "oracle")
    with pytest.raises(OracleError, match="RMAN-06056"):
        whole.restore(oracle, whole.backup_area(oracle), "a-password")
    assert not any("OPEN RESETLOGS" in script for script in podman.scripts("oracle"))


def test_a_backup_from_elsewhere_ends_with_its_own_last_log(podman: FakePodman) -> None:
    podman.on("oracle", "MAX\\(sequence#\\)", '"412"')
    source = whole.Source("/opt/oracle/backup/export", "/opt/oracle/backup/export/control.bkp", True)
    whole.restore(Instance(podman, "oracle"), source, "a-password")
    steps = order(
        podman,
        "oracle",
        "STARTUP FORCE NOMOUNT",
        "mv /opt/oracle/backup/FREE /opt/oracle/backup/replaced/",
        "RESTORE CONTROLFILE FROM '/opt/oracle/backup/export/control.bkp'",
        "SET UNTIL SEQUENCE 413 THREAD 1;\n  RESTORE DATABASE;\n  RECOVER DATABASE;",
        "rm -f /data/temp01.dbf /data/BOPROD/temp01.dbf",
        "OPEN RESETLOGS",
    )
    assert steps == sorted(steps)


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (Done(1, "ORA-01187: cannot read from file  because it failed verification tests"), "ORA-01187"),
        ("", "the root has no temporary file after the restore"),
    ],
)
def test_a_database_that_cannot_use_its_temporary_files_is_not_restored(
    podman: FakePodman, answer: str | Done, error: str
) -> None:
    podman.on("oracle", "dba_temp_files", answer)
    oracle = Instance(podman, "oracle")
    with pytest.raises(BackupError, match=error):
        whole.restore(oracle, whole.backup_area(oracle), "a-password")


def test_an_empty_backup_area_stops_a_restore_before_it_begins(podman: FakePodman) -> None:
    podman.on("oracle", "ls -t", "")
    with pytest.raises(BackupError, match="the backup area is empty"):
        whole.backup_area(Instance(podman, "oracle"))


def test_rman_has_to_call_the_backup_complete(podman: FakePodman) -> None:
    assert nightly.back_up(Instance(podman, "oracle")) == nightly.Backup(95, 3221225472, 524288000)
    podman.on("oracle", "ORDER BY session_key DESC", '"FAILED","3","0","0"')
    with pytest.raises(BackupError, match="reports the backup as FAILED"):
        nightly.back_up(Instance(podman, "oracle"))


def test_missing_rows_come_back_and_the_others_stay(podman: FakePodman) -> None:
    podman.on("oracle-restored", "SELECT table_name", '"DOCUMENTS"\n"DOCUMENT_HISTORY"')
    podman.on("oracle", r"COUNT\(\*\)\) FROM BO_OWNER.DOCUMENT_HISTORY", '"3"', '"240"')
    podman.on("oracle", "impdp", Done(5, "", "Job completed with 3 error(s)"))
    counts = rows.bring_back(
        podman, Instance(podman, "oracle"), Instance(podman, "oracle-restored"), "BOPROD", "document_history"
    )

    assert counts == (3, 240)
    assert podman.loaded == [("oracle", "cat /opt/oracle/oradata/rows/rows.dmp in oracle-restored")]


def test_data_pump_says_why_it_could_not(podman: FakePodman) -> None:
    podman.on("oracle-restored", "SELECT table_name", '"DOCUMENT_HISTORY"')
    podman.on("oracle", r"COUNT\(\*\)", '"3"')
    podman.on("oracle-restored", "expdp", Done(1, "", "UDE-00008: operation generated ORACLE error 942\n"))
    with pytest.raises(OracleError, match=r"^expdp: UDE-00008"):
        rows.bring_back(
            podman,
            Instance(podman, "oracle"),
            Instance(podman, "oracle-restored"),
            "BOPROD",
            "document_history",
        )
    assert podman.loaded == []


def test_only_a_table_of_the_application_can_come_back(podman: FakePodman) -> None:
    podman.on("oracle-restored", "SELECT table_name", '"DOCUMENTS"')
    with pytest.raises(BackupError, match="no table USER"):
        rows.bring_back(
            podman, Instance(podman, "oracle"), Instance(podman, "oracle-restored"), "BOPROD", "user$ --"
        )


def test_there_is_nothing_to_prove_without_the_application(podman: FakePodman) -> None:
    podman.on("oracle", "cdb_users", "")
    with pytest.raises(BackupError, match="no open database has Business Online"):
        proof.prove(Instance(podman, "oracle"), Copy(podman), "image")

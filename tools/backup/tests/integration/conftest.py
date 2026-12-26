"""A real Oracle, set up as the lab does it: its image, its volumes, the DBA's scripts and the migrations. In
the pipeline Docker runs the containers, behind a podman that hands everything on. A desktop with the lab must
not run these tests, as the containers have the names of the lab's own."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from textwrap import indent

import pytest

from bobackup.backups import Backups
from bobackup.cli import REPO
from bobackup.oracle import Instance
from bobackup.podman import Done, Podman, execute

NETWORK = "bankops-prod"
PDB = "BOPROD"


def _version(name: str) -> str:
    versions = (REPO / "infra/ansible/inventories/lab/group_vars/all/versions.yml").read_text()
    found = re.search(rf"^{name}: (\S+)$", versions, re.M)
    assert found, f"versions.yml has no {name}"
    return found[1]


ORACLE_IMAGE, FLYWAY_IMAGE = _version("oracle_image"), _version("flyway_image")
ALERT_LOG = "/opt/oracle/diag/rdbms/free/FREE/trace/alert_FREE.log"


def _aloud(argv: Sequence[str], stdin: str) -> Done:
    """Runs a command, and shows the pipeline's log what SQL*Plus and RMAN were asked and what they said, and
    after an error what the instance wrote down. Its container may be gone when somebody reads this."""
    began = time.monotonic()
    done = execute(argv, stdin)
    if not {"sqlplus", "rman", "expdp", "impdp"} & set(argv):
        return done
    print(f"\n$ {' '.join(argv[2:])}   [{time.monotonic() - began:.0f} s, exit {done.code}]")
    print(indent(stdin.strip()[-1500:], "  < "))
    print(indent((done.out + done.err).strip()[-6000:], "  > "))
    if done.code != 0:
        container = next(name for name in ("oracle", "oracle-restored") if name in argv)
        alert = execute(["podman", "exec", container, "tail", "-n", "60", ALERT_LOG], "")
        print(indent(alert.out + alert.err, "  ! "))
    return done


@pytest.fixture(scope="session")
def podman(tmp_path_factory: pytest.TempPathFactory) -> Podman:
    if os.environ.get("TEST_ORACLE_BACKUPS") != "1":
        pytest.skip("set TEST_ORACLE_BACKUPS=1 on a machine without the lab")
    stand_in = tmp_path_factory.mktemp("bin") / "podman"
    stand_in.write_text('#!/bin/sh\nexec docker "$@"\n')
    stand_in.chmod(0o755)
    os.environ["PATH"] = f"{stand_in.parent}:{os.environ['PATH']}"
    return Podman(_aloud)


class Lab:
    """Oracle as roles/oracle_db runs it, and a state directory with its password."""

    def __init__(self, podman: Podman, state: Path) -> None:
        self.podman = podman
        self.state = state
        self.said: list[str] = []
        self.oracle = Instance(podman, "oracle")
        self.backups = Backups(podman, state, lambda: Done(0, ""), self._say)

    def start_oracle(self, password: str, made_by: str = ORACLE_IMAGE) -> None:
        """An Oracle that has nothing yet but its own databases and an empty one for prod. Another image may
        have made them, as on a desktop whose lab is older than its image."""
        secret = self.state / "secrets/oracle-sys"
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text(password)
        call = self.podman.call
        for volume in ("bankops-oracle-data", "bankops-oracle-backup"):
            call("volume", "create", volume)
        # What the U of the volume does in the lab's unit.
        call(
            *("run", "--rm", "--user", "root", "--volume", "bankops-oracle-backup:/backup"),
            *("--entrypoint", "chown", ORACLE_IMAGE, "oracle", "/backup"),
        )
        for image in dict.fromkeys((made_by, ORACLE_IMAGE)):
            if self.podman.runs("oracle"):
                call("stop", "-t", "120", "oracle")
                call("rm", "oracle")
            call(
                *("run", "--detach", "--name", "oracle", "--network", NETWORK, "--memory", "3g"),
                *("--env", f"ORACLE_PASSWORD={password}", "--env", f"ORACLE_DATABASE={PDB}"),
                *("--volume", "bankops-oracle-data:/opt/oracle/oradata"),
                *("--volume", "bankops-oracle-backup:/opt/oracle/backup"),
                image,
            )
            self.wait_for(lambda: self.podman.exec("oracle", ["healthcheck.sh", PDB]).code == 0)
        for script in ("redo_logs", "backup_area", "archived_logs"):
            print(self.oracle.sql((REPO / f"db/admin/{script}.sql").read_text()))
        self.wait_for(lambda: self.podman.exec("oracle", ["healthcheck.sh", PDB]).code == 0)

    def remove_oracle(self) -> None:
        self.podman.remove("oracle", "bankops-oracle-data", "bankops-oracle-backup")

    def install_business_online(self) -> None:
        users = "".join(
            f"DEFINE {name}_password = 'It-{name}-1'\n"
            for name in ("owner", "web", "backoffice", "b2", "support")
        )
        self.oracle.sql(users + (REPO / "db/admin/app_users.sql").read_text(), PDB)
        self.podman.call(
            *("run", "--rm", "--network", NETWORK, "--env", "FLYWAY_PASSWORD=It-owner-1"),
            *("--volume", f"{REPO}/db/migrations:/flyway/sql:ro", FLYWAY_IMAGE),
            *(f"-url=jdbc:oracle:thin:@//oracle:1521/{PDB}", "-user=bo_owner"),
            *("-locations=filesystem:/flyway/sql", "migrate"),
        )

    def pay(self, tag: str, payments: int) -> None:
        """Stores payments with their history, as bo-web and B2 leave them behind."""
        self.oracle.sql(
            f"""
ALTER SESSION SET CURRENT_SCHEMA = bo_owner;
DECLARE
  l_client     clients.id%TYPE;
  l_submission submissions.id%TYPE;
  l_document   documents.id%TYPE;
BEGIN
  MERGE INTO clients c USING (SELECT '40000001' code FROM dual) s ON (c.code = s.code)
   WHEN NOT MATCHED THEN INSERT (code, name) VALUES (s.code, 'ТОВ «Лаб Зерно»');
  SELECT id INTO l_client FROM clients WHERE code = '40000001';
  MERGE INTO accounts a USING (SELECT 'UA593999990000000002600100001' iban FROM dual) s ON (a.iban = s.iban)
   WHEN NOT MATCHED THEN INSERT (iban, client_id) VALUES (s.iban, l_client);
  INSERT INTO submissions (client_id, msg_id, request_sha256)
  VALUES (l_client, '{tag}', STANDARD_HASH('{tag}', 'SHA256')) RETURNING id INTO l_submission;
  FOR payment IN 1 .. {payments} LOOP
    INSERT INTO documents (submission_id, client_id, end_to_end_id, payer_iban, payee_iban, payee_name,
                           payee_tax_id, amount_minor, currency, purpose)
    VALUES (l_submission, l_client, 'E2E-' || payment, 'UA593999990000000002600100001',
            'UA963888880000000002600900001', 'ПрАТ «Постачальник»', '12345678', 100 * payment, 'UAH',
            'Оплата за зерно')
    RETURNING id INTO l_document;
    INSERT INTO document_history (document_id, to_status, actor) VALUES (l_document, 'SUBMITTED', 'client');
    INSERT INTO document_events (document_id, event_type) VALUES (l_document, 'document.submitted');
  END LOOP;
  COMMIT;
END;
/""",
            PDB,
        )

    def write_temporary_data(self) -> None:
        """As the statement of a busy day does, and every large sort: 200 KB in Oracle's temporary files."""
        self.oracle.sql(
            """
DECLARE
  l_text CLOB;
BEGIN
  DBMS_LOB.CREATETEMPORARY(l_text, FALSE);
  FOR i IN 1 .. 200 LOOP
    DBMS_LOB.WRITEAPPEND(l_text, 1000, RPAD('x', 1000, 'x'));
  END LOOP;
END;
/""",
            PDB,
        )

    def count(self, table: str, where: str = "1 = 1") -> int:
        (rows,) = self.oracle.row(f"SELECT TO_CHAR(COUNT(*)) FROM bo_owner.{table} WHERE {where}", PDB)
        return int(rows)

    def wait_for(self, ready: Callable[[], bool], within_s: float = 600) -> None:
        deadline = time.monotonic() + within_s
        while not ready():
            assert time.monotonic() < deadline, self.podman.call("logs", "--tail", "60", "oracle")
            time.sleep(3)

    def _say(self, text: str) -> None:
        print(text)
        self.said.append(text)


@pytest.fixture(scope="module")
def made_by() -> str:
    """The image that the databases come from."""
    return ORACLE_IMAGE


@pytest.fixture(scope="module")
def lab(podman: Podman, made_by: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lab]:
    podman.call("network", "create", NETWORK)
    lab = Lab(podman, tmp_path_factory.mktemp("state"))
    lab.start_oracle("ItSystem1", made_by)
    lab.install_business_online()
    yield lab
    lab.remove_oracle()
    podman.call("network", "rm", NETWORK)

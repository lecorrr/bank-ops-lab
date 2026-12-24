"""Against a database that db/admin/app_users.sql and the migrations have prepared, as CI has one."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import oracledb
import pytest

from bodrill.desktop import run
from bodrill.lab import REPO
from bodrill.oracle import COPY, JOB, Database

from .conftest import required_env

PAYER = "UA323999990000000002600100002"
ZABBIX_QUERIES = REPO / "infra/ansible/roles/oracle_checks/files"
RUNBOOKS = [path for path in sorted((REPO / "docs/runbooks").glob("*.md")) if "```sql" in path.read_text()]
NO_LOCK = {"OLDEST_SECONDS": 0, "WAITING": 0, "LOCKS": "none"}
RESOURCE_BUSY = 54
NO_ROOM_FOR_TABLE, NO_ROOM_FOR_INDEX = 1653, 1654
#: The container, which the lab and the pipeline call the same.
ORACLE = "oracle"


class Session:
    """One statement at a time, each as this user and in a transaction of its own that ends in a rollback."""

    def __init__(self, dsn: str, user: str, password: str) -> None:
        self._dsn = dsn
        self._user = user
        self._password = password

    def connect(self) -> oracledb.Connection:
        connection = oracledb.connect(user=self._user, password=self._password, dsn=self._dsn)
        connection.current_schema = "BO_OWNER"
        return connection

    def refusal(self, statement: str) -> int:
        """The number of the error that a statement ends with, or 0."""
        with self.connect() as connection, connection.cursor() as cursor:
            try:
                cursor.execute(statement)
            except oracledb.DatabaseError as e:
                return int(e.args[0].code)
            return 0


class Dba(Session):
    """A second session, to look at what the drill has done."""

    def __init__(self, dsn: str, password: str) -> None:
        super().__init__(dsn, "system", password)

    def growth(self) -> list[tuple[object, ...]]:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT file_id, autoextensible, maxbytes, increment_by FROM dba_data_files ORDER BY 1"
            )
            return list(cursor.fetchall())

    def submit(self, payments: int) -> int:
        """Stores a file with this many payments, as bo-web does, and returns the number of the last one."""
        tag = uuid.uuid4().hex[:12]
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "MERGE INTO clients c USING (SELECT '40000098' code FROM dual) s ON (c.code = s.code)"
                " WHEN NOT MATCHED THEN INSERT (code, name) VALUES (s.code, 'ТОВ «Навчання»')"
            )
            cursor.execute(
                "MERGE INTO accounts a"
                " USING (SELECT :iban iban, id FROM clients WHERE code = '40000098') s ON (a.iban = s.iban)"
                " WHEN NOT MATCHED THEN INSERT (iban, client_id) VALUES (s.iban, s.id)",
                iban=PAYER,
            )
            cursor.execute(
                "INSERT INTO submissions (client_id, msg_id, request_sha256)"
                " SELECT id, :tag, STANDARD_HASH(:tag, 'SHA256') FROM clients WHERE code = '40000098'",
                tag=tag,
            )
            cursor.execute(
                "INSERT INTO documents (submission_id, client_id, end_to_end_id, payer_iban, payee_iban,"
                "                       payee_name, payee_tax_id, amount_minor, currency, purpose)"
                " SELECT s.id, s.client_id, 'E2E-' || n.position, :payer, 'UA963888880000000002600900001',"
                "        'ТОВ «Постачальник»', '12345678', 15000, 'UAH', 'Оплата'"
                "   FROM submissions s"
                "  CROSS JOIN (SELECT LEVEL AS position FROM dual CONNECT BY LEVEL <= :payments) n"
                "  WHERE s.msg_id = :tag",
                payer=PAYER,
                payments=payments,
                tag=tag,
            )
            cursor.execute(
                "INSERT INTO document_events (document_id, event_type)"
                " SELECT d.id, 'document.submitted' FROM documents d"
                "   JOIN submissions s ON s.id = d.submission_id WHERE s.msg_id = :tag",
                tag=tag,
            )
            cursor.execute(
                "SELECT MAX(d.id) FROM documents d JOIN submissions s ON s.id = d.submission_id"
                " WHERE s.msg_id = :tag",
                tag=tag,
            )
            row = cursor.fetchone()
            connection.commit()
        assert row is not None
        return int(row[0])


class Zabbix:
    """The lab's own checks, asked as the monitoring user in the root container, where Zabbix asks them."""

    def __init__(self, address: str, password: str) -> None:
        self._dsn = f"{address}/FREE"
        self._password = password

    def ask(self, query: str) -> dict[str, object]:
        text = (ZABBIX_QUERIES / f"{query}.sql").read_text(encoding="utf-8")
        with (
            oracledb.connect(user="c##zabbix_mon", password=self._password, dsn=self._dsn) as connection,
            connection.cursor() as cursor,
        ):
            cursor.execute(text)
            names = [column.name for column in cursor.description or ()]
            (row,) = cursor.fetchall()
            return dict(zip(names, row, strict=True))

    def ask_until(
        self, query: str, done: Callable[[dict[str, object]], bool], within_s: float = 60
    ) -> dict[str, object]:
        deadline = time.monotonic() + within_s
        while not done(answer := self.ask(query)) and time.monotonic() < deadline:
            time.sleep(1)
        return answer


def _nobody_holds_any(row: dict[str, object]) -> bool:
    return row["LOCKS"] == "none"


@pytest.fixture(scope="module")
def zabbix() -> Zabbix:
    address, _, _ = required_env("TEST_ORACLE_DSN").partition("/")
    return Zabbix(address, required_env("TEST_ORACLE_ZABBIX_PASSWORD"))


@pytest.fixture(scope="module")
def dba() -> Dba:
    return Dba(required_env("TEST_ORACLE_DSN"), required_env("TEST_ORACLE_SYSTEM_PASSWORD"))


@pytest.fixture(scope="module")
def support() -> Session:
    """Who make sql opens a session as."""
    return Session(
        required_env("TEST_ORACLE_DSN"), "bo_support", required_env("TEST_ORACLE_SUPPORT_PASSWORD")
    )


@pytest.fixture
def facts() -> dict[str, str]:
    return {}


@pytest.fixture
def database(dba: Dba, facts: dict[str, str]) -> Iterator[Database]:
    address, _, pdb = required_env("TEST_ORACLE_DSN").partition("/")
    opened = Database.of(pdb, required_env("TEST_ORACLE_SYSTEM_PASSWORD"), address)
    yield opened
    opened.release_documents()
    opened.give_room_back(facts)


def test_a_job_keeps_the_documents_until_it_is_ended(database: Database, dba: Dba) -> None:
    insert = "LOCK TABLE documents IN ROW EXCLUSIVE MODE"  # what an INSERT needs of the table
    assert dba.refusal(f"{insert} NOWAIT") == 0

    database.hold_documents(within_s=600)
    assert dba.refusal(f"{insert} NOWAIT") == RESOURCE_BUSY
    assert database.release_documents() == [f"the job BO_OWNER.{JOB}"]
    # Oracle cleans up after the job's session in the background, and takes over half a minute for it
    # unless somebody waits for the lock, as an upload does.
    assert dba.refusal(f"{insert} WAIT 120") == 0
    assert not database.documents_are_held()
    assert database.release_documents() == []


def test_zabbix_names_the_job_that_keeps_the_documents(database: Database, dba: Dba, zabbix: Zabbix) -> None:
    dba.submit(1)  # from here on the client and its account are there, and two uploads do not both add them
    assert zabbix.ask_until("held_locks", _nobody_holds_any) == NO_LOCK

    database.hold_documents(within_s=600)
    held = zabbix.ask_until("held_locks", lambda row: not _nobody_holds_any(row))
    with ThreadPoolExecutor() as clients:
        uploads = [clients.submit(dba.submit, 1) for _ in range(2)]
        try:
            waited_for = zabbix.ask_until("held_locks", lambda row: row["WAITING"] == len(uploads))
        finally:
            database.release_documents()
        assert all(upload.result(timeout=60) for upload in uploads)
    job = rf"DOCUMENTS exclusively by the job {JOB} \(session \d+,\d+\) in BOTEST"
    assert re.fullmatch(job, str(held["LOCKS"]))
    assert int(str(held["OLDEST_SECONDS"])) > 1
    # The two have locks of their own, and are not named: they only wait.
    assert re.fullmatch(rf"{job}, and 2 wait", str(waited_for["LOCKS"]))
    assert zabbix.ask_until("held_locks", _nobody_holds_any) == NO_LOCK


def test_zabbix_names_a_transaction_that_somebody_left_open(dba: Dba, zabbix: Zabbix) -> None:
    document_id = dba.submit(1)
    with dba.connect() as tool, tool.cursor() as cursor:
        cursor.execute("UPDATE documents SET purpose = purpose WHERE id = :id", id=document_id)
        held = zabbix.ask_until("held_locks", lambda row: not _nobody_holds_any(row))
        tool.rollback()

    assert re.fullmatch(
        r"rows of DOCUMENTS by SYSTEM in .+ \(session \d+,\d+\) in BOTEST", str(held["LOCKS"])
    )
    assert zabbix.ask_until("held_locks", _nobody_holds_any) == NO_LOCK


def test_a_full_tablespace_takes_no_payments_until_it_has_room(
    database: Database, dba: Dba, facts: dict[str, str], zabbix: Zabbix
) -> None:
    before = dba.growth()
    dba.submit(1)
    assert database.free_share() > 0.1
    assert zabbix.ask("fixed_data_files") == {"FILES": 0, "NAMES": "none"}

    database.fill(facts)
    assert database.free_share() < 0.05
    # Oracle answers a query on a CDB view from its cache for 30 seconds.
    fixed = zabbix.ask_until("fixed_data_files", lambda row: row["FILES"] == 1)
    assert re.fullmatch(rf"BOTEST USERS, file {facts['file_id']} with \d+ MB", str(fixed["NAMES"]))
    refused = 0
    for _ in range(100):
        try:
            dba.submit(100)
        except oracledb.DatabaseError as e:
            refused = e.args[0].code
            break
    assert refused in {NO_ROOM_FOR_TABLE, NO_ROOM_FOR_INDEX}

    table, growth = database.give_room_back(facts)
    assert table == f"the table BO_OWNER.{COPY}"
    assert growth.startswith(f"AUTOEXTEND of data file {facts['file_id']}, which was OFF and is ON NEXT")
    assert dba.growth() == before
    assert database.free_share() > 0.1
    dba.submit(100)
    assert database.give_room_back(facts) == []


@pytest.mark.parametrize("runbook", RUNBOOKS, ids=lambda path: path.stem)
def test_the_support_may_ask_what_a_runbook_asks(dba: Dba, support: Session, runbook: Path) -> None:
    blocks = re.findall(r"^ *```sql\n(.*?)^ *```", runbook.read_text(encoding="utf-8"), re.M | re.S)
    statements = [text.strip() for block in blocks for text in block.split(";")]
    questions = [text for text in statements if text.startswith("SELECT ")]
    # The other repairs end sessions or change data files, and need a number that only an incident has.
    updates = [text for text in statements if text.startswith("UPDATE ")]

    assert questions
    assert {text: support.refusal(text) for text in questions} == dict.fromkeys(questions, 0)
    assert {text: dba.refusal(text) for text in updates} == dict.fromkeys(updates, 0)


def _start_oracle(within_s: float = 300) -> None:
    run(["docker", "start", ORACLE])
    deadline = time.monotonic() + within_s
    while run(["docker", "inspect", "--format", "{{.State.Health.Status}}", ORACLE]).strip() != "healthy":
        assert time.monotonic() < deadline, "Oracle has not come back"
        time.sleep(1)


def test_zabbix_tells_a_power_cut_from_a_shutdown(dba: Dba, zabbix: Zabbix) -> None:
    dba.submit(100)
    run(["docker", "kill", ORACLE])
    _start_oracle()
    after_a_kill = zabbix.ask("recovery")

    run(["docker", "stop", "--time", "120", ORACLE])
    _start_oracle()
    after_a_shutdown = zabbix.ask("recovery")

    said = "grep -i -B1 recover $(find /opt/oracle/diag -name 'alert_*.log') | tail -n 60"
    assert (after_a_kill["RECOVERIES"], after_a_shutdown["RECOVERIES"]) == (1, 0), run(
        ["docker", "exec", ORACLE, "sh", "-c", said]
    )

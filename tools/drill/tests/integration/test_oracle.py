"""Against a database that db/admin/app_users.sql and the migrations have prepared, as CI has one."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import oracledb
import pytest

from bodrill.errors import DrillError
from bodrill.lab import REPO
from bodrill.oracle import COPY, JOB, Database

from .conftest import required_env

PAYER = "UA323999990000000002600100002"
RUNBOOKS = [path for path in sorted((REPO / "docs/runbooks").glob("*.md")) if "```sql" in path.read_text()]
RESOURCE_BUSY = 54
NO_ROOM_FOR_TABLE, NO_ROOM_FOR_INDEX = 1653, 1654


class Dba:
    """A second session, to look at what the drill has done."""

    def __init__(self, dsn: str, password: str) -> None:
        self._dsn = dsn
        self._password = password

    def connect(self) -> oracledb.Connection:
        connection = oracledb.connect(user="system", password=self._password, dsn=self._dsn)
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


@pytest.fixture(scope="module")
def dba() -> Dba:
    return Dba(required_env("TEST_ORACLE_DSN"), required_env("TEST_ORACLE_SYSTEM_PASSWORD"))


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
    insert = "LOCK TABLE documents IN ROW EXCLUSIVE MODE NOWAIT"  # what an INSERT needs of the table
    assert dba.refusal(insert) == 0

    database.hold_documents(within_s=600)
    assert dba.refusal(insert) == RESOURCE_BUSY
    assert database.release_documents() == [f"the job BO_OWNER.{JOB}"]
    # Oracle cleans up after the job's session in the background.
    deadline = time.monotonic() + 30
    while dba.refusal(insert) and time.monotonic() < deadline:
        time.sleep(1)
    assert dba.refusal(insert) == 0
    assert not database.documents_are_held()
    assert database.release_documents() == []


def test_a_full_tablespace_takes_no_payments_until_it_has_room(
    database: Database, dba: Dba, facts: dict[str, str]
) -> None:
    before = dba.growth()
    dba.submit(1)
    assert database.free_share() > 0.1

    database.fill(facts)
    assert database.free_share() < 0.05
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


def test_an_event_counts_as_sent_until_it_is_sent_again(database: Database, dba: Dba) -> None:
    document_id = dba.submit(1)

    event_id = database.lose_event(document_id)
    with pytest.raises(DrillError, match=f"payment {document_id} has no event that still waits"):
        database.lose_event(document_id)
    assert database.send_event_again(document_id)
    assert database.lose_event(document_id) == event_id


def test_the_event_of_a_decided_payment_is_not_sent_again(database: Database, dba: Dba) -> None:
    document_id = dba.submit(1)
    database.lose_event(document_id)
    with dba.connect() as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE documents SET status = 'REJECTED' WHERE id = :id", id=document_id)
        connection.commit()

    assert not database.send_event_again(document_id)


@pytest.mark.parametrize("runbook", RUNBOOKS, ids=lambda path: path.stem)
def test_what_a_runbook_asks_the_database_is_sql(dba: Dba, runbook: Path) -> None:
    blocks = re.findall(r"^ *```sql\n(.*?)^ *```", runbook.read_text(encoding="utf-8"), re.M | re.S)
    statements = [text.strip() for block in blocks for text in block.split(";")]
    # The others end sessions or change data files, and need a number that only an incident has.
    harmless = [text for text in statements if re.match(r"(SELECT|UPDATE)\b", text)]

    assert harmless
    assert {text: dba.refusal(text) for text in harmless} == dict.fromkeys(harmless, 0)

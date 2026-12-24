"""These need the real thing. On a laptop they skip where it is not configured; in the pipeline (CI is set) a
missing service is a failure."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import oracledb
import pytest

PAYER = "UA323999990000000002600100002"


def required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if value:
        return value
    if os.environ.get("CI"):
        pytest.fail(f"{name} is not set in the pipeline")
    pytest.skip(f"set {name} to run against a real service")


def podman_is_docker(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lab calls podman, and in the pipeline Docker runs Oracle, in a container with the same name. So a
    podman that hands everything on to Docker comes first in the path."""
    podman = directory / "bin/podman"
    podman.parent.mkdir()
    podman.write_text('#!/bin/sh\nexec docker "$@"\n')
    podman.chmod(0o755)
    monkeypatch.setenv("PATH", f"{podman.parent}:{os.environ['PATH']}")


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
                "INSERT INTO document_history (document_id, to_status, actor)"
                " SELECT d.id, 'SUBMITTED', 'client:40000098' FROM documents d"
                "   JOIN submissions s ON s.id = d.submission_id WHERE s.msg_id = :tag",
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

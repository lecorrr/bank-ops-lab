"""Runs the store against a database prepared by db/admin/app_users.sql and the Flyway
migrations (CI does both; on the desktop the lab database has them)."""

from __future__ import annotations

import hashlib
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import oracledb
import pytest

from b2side.camt053 import BANK_ZONE
from b2side.contracts import Action, Decision, DocumentStatus, EventType, Posting, Statement
from b2side.errors import PermanentError, UnknownDocumentError
from b2side.oracle_store import OracleStore
from tests.integration.conftest import required_env

pytestmark = pytest.mark.oracle

PAYER = "UA593999990000000002600100001"
PAYEE = "UA963888880000000002600900001"


@pytest.fixture
async def store() -> AsyncIterator[OracleStore]:
    dsn = required_env("TEST_ORACLE_DSN")
    opened = OracleStore.open(dsn, "bo_b2", required_env("TEST_ORACLE_B2_PASSWORD"), "BO_OWNER", pool_max=2)
    yield opened
    await opened.close()


def owner_connection() -> oracledb.Connection:
    return oracledb.connect(
        user="bo_owner",
        password=required_env("TEST_ORACLE_OWNER_PASSWORD"),
        dsn=required_env("TEST_ORACLE_DSN"),
    )


def _insert_returning_id(cursor: oracledb.Cursor, sql: str, **binds: object) -> int:
    new_id = cursor.var(oracledb.NUMBER)
    cursor.execute(sql + " RETURNING id INTO :new_id", new_id=new_id, **binds)
    return int(new_id.getvalue()[0])


def insert_submitted_document(amount_minor: int = 10_000) -> tuple[int, int]:
    """Writes what bo-web writes for an upload; returns the document id and its outbox event id."""
    tag = uuid.uuid4().hex[:12]
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            MERGE INTO clients c USING (SELECT '40000099' code FROM dual) s ON (c.code = s.code)
            WHEN NOT MATCHED THEN INSERT (code, name) VALUES (s.code, 'ТОВ «Інтеграційний тест»')"""
        )
        cursor.execute("SELECT id FROM clients WHERE code = '40000099'")
        (client,) = cursor.fetchone()
        cursor.execute(
            """
            MERGE INTO accounts a USING (SELECT :iban iban FROM dual) s ON (a.iban = s.iban)
            WHEN NOT MATCHED THEN INSERT (iban, client_id) VALUES (s.iban, :client)""",
            iban=PAYER,
            client=client,
        )
        submission = _insert_returning_id(
            cursor,
            "INSERT INTO submissions (client_id, msg_id, request_sha256) VALUES (:c, :m, :h)",
            c=client,
            m=f"IT-{tag}",
            h=hashlib.sha256(tag.encode()).digest(),
        )
        document = _insert_returning_id(
            cursor,
            """
            INSERT INTO documents (submission_id, client_id, end_to_end_id, payer_iban, payee_iban,
                                   payee_name, payee_tax_id, amount_minor, currency, purpose)
            VALUES (:s, :c, 'E2E-1', :payer, :payee,
                    'ТОВ «Постачальник»', '12345678', :amount, 'UAH', 'Оплата')""",
            s=submission,
            c=client,
            payer=PAYER,
            payee=PAYEE,
            amount=amount_minor,
        )
        event = _insert_returning_id(
            cursor,
            "INSERT INTO document_events (document_id, event_type) VALUES (:d, 'document.submitted')",
            d=document,
        )
        connection.commit()
        return document, event


async def test_a_document_is_read_as_the_b2_user(store: OracleStore) -> None:
    document_id, _ = insert_submitted_document(amount_minor=125_050)

    document = await store.load_document(document_id)

    assert document is not None
    assert (document.status, document.amount_minor, document.payee_name) == (
        DocumentStatus.SUBMITTED,
        125_050,
        "ТОВ «Постачальник»",
    )
    assert await store.load_document(999_999_999) is None


async def test_claimed_events_are_marked_published_only_when_confirmed(store: OracleStore) -> None:
    _, event_id = insert_submitted_document()

    async with store.pending(500) as batch:
        claimed = {event.id: event for event in batch.events}
        assert claimed[event_id].event_type is EventType.SUBMITTED
        # Not marked: leaving the block commits nothing for it.
    async with store.pending(500) as batch:
        assert event_id in {event.id for event in batch.events}
        batch.mark_published(event_id)
    async with store.pending(500) as batch:
        assert event_id not in {event.id for event in batch.events}


def published(event_id: int, minutes_ago: int, waited_minutes: int = 0) -> None:
    """As if RabbitMQ had confirmed the event that long ago, after it had waited in the outbox before."""
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE document_events
               SET published_at = SYSTIMESTAMP - NUMTODSINTERVAL(:ago, 'MINUTE'),
                   created_at = SYSTIMESTAMP - NUMTODSINTERVAL(:ago + :waited, 'MINUTE')
             WHERE id = :id""",
            ago=minutes_ago,
            waited=waited_minutes,
            id=event_id,
        )
        connection.commit()


async def test_the_event_of_a_document_that_does_not_move_is_pending_again(store: OracleStore) -> None:
    lost_id, lost = insert_submitted_document()
    _, recent = insert_submitted_document()
    decided_id, answered = insert_submitted_document()
    await store.record_decision(decided_id, Decision(Action.REJECT, "blocked-payees", "x"))
    published(lost, minutes_ago=4)
    published(recent, minutes_ago=2)
    published(answered, minutes_ago=4)

    reopened = {event.id: event for event in await store.reopen_unanswered(180)}

    assert reopened.keys() & {lost, recent, answered} == {lost}
    assert (reopened[lost].document_id, reopened[lost].event_type) == (lost_id, EventType.SUBMITTED)
    async with store.pending(500) as batch:
        assert {event.id for event in batch.events} >= {lost}
        batch.mark_published(lost)
    assert lost not in {event.id for event in await store.reopen_unanswered(180)}


async def test_each_time_an_event_is_reopened_after_twice_as_long(store: OracleStore) -> None:
    _, event_id = insert_submitted_document()

    published(event_id, minutes_ago=10, waited_minutes=12)
    assert event_id not in {event.id for event in await store.reopen_unanswered(180)}
    published(event_id, minutes_ago=13, waited_minutes=12)
    assert event_id in {event.id for event in await store.reopen_unanswered(180)}


async def test_an_accepted_document_waits_for_its_own_event(store: OracleStore) -> None:
    document_id, submitted = insert_submitted_document()
    await store.record_decision(document_id, Decision(Action.ACCEPT, "routine-payments", "x"))
    async with store.pending(500) as batch:
        (accepted,) = [
            event.id
            for event in batch.events
            if event.document_id == document_id and event.event_type is EventType.ACCEPTED
        ]
    published(submitted, minutes_ago=9)
    published(accepted, minutes_ago=4)

    reopened = {event.id for event in await store.reopen_unanswered(180)}

    assert reopened & {submitted, accepted} == {accepted}


async def test_a_decision_and_a_posting_go_through_the_workflow_package(store: OracleStore) -> None:
    document_id, _ = insert_submitted_document()

    await store.record_decision(document_id, Decision(Action.ACCEPT, "routine-payments", "Routine payment"))
    await store.record_decision(document_id, Decision(Action.MANUAL, "large-amount", "redelivered, ignored"))
    await store.record_posting(document_id, Posting(posted=True, reference="CBS-IT-1", reason=None))

    document = await store.load_document(document_id)
    assert document is not None
    assert document.status is DocumentStatus.POSTED


async def test_workflow_errors_become_permanent_errors(store: OracleStore) -> None:
    document_id, _ = insert_submitted_document()

    with pytest.raises(UnknownDocumentError):
        await store.record_decision(999_999_999, Decision(Action.ACCEPT, "routine-payments", "x"))
    with pytest.raises(PermanentError, match="BO-0002"):
        await store.record_posting(document_id, Posting(posted=True, reference="CBS-IT-2", reason=None))


async def test_ping_reports_a_working_connection(store: OracleStore) -> None:
    assert await store.ping()


def add_account(days_ago: int) -> str:
    """An account that has been here for that many days, and has no statement."""
    iban = "UA" + "".join(random.choices("0123456789", k=27))  # noqa: S311 - only has to be new
    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            MERGE INTO clients c USING (SELECT '40000099' code FROM dual) s ON (c.code = s.code)
            WHEN NOT MATCHED THEN INSERT (code, name) VALUES (s.code, 'ТОВ «Інтеграційний тест»')"""
        )
        cursor.execute(
            """
            INSERT INTO accounts (iban, client_id, statements_from)
            SELECT :iban, id, :statements_from FROM clients WHERE code = '40000099'""",
            iban=iban,
            statements_from=bank_day(days_ago),
        )
        connection.commit()
    return iban


def bank_day(days_ago: int) -> date:
    return datetime.now(tz=UTC).astimezone(BANK_ZONE).date() - timedelta(days=days_ago)


async def missing_days(store: OracleStore, iban: str) -> list[date]:
    return [day for account, day in await store.missing_statements() if account == iban]


async def test_every_day_that_is_over_misses_a_statement_until_it_has_one(store: OracleStore) -> None:
    iban = add_account(days_ago=2)
    assert await missing_days(store, iban) == [bank_day(2), bank_day(1)]

    await store.publish_statement(Statement(iban, bank_day(2), 100, 100, ()), "<Document/>")

    assert await missing_days(store, iban) == [bank_day(1)]


async def test_a_day_keeps_its_first_statement_however_long_it_is(store: OracleStore) -> None:
    iban = add_account(days_ago=1)
    long = "<Document>" + "Оплата за зерно. " * 6_000 + "</Document>"

    await store.publish_statement(Statement(iban, bank_day(1), 500, 100, ()), long)
    await store.publish_statement(Statement(iban, bank_day(1), 0, 0, ()), "<Document/>")

    with owner_connection() as connection, connection.cursor() as cursor:
        oracledb.defaults.fetch_lobs = False
        cursor.execute("SELECT opening_minor, closing_minor, content FROM statements WHERE iban = :i", i=iban)
        assert cursor.fetchall() == [(500, 100, long)]


async def test_there_is_no_statement_of_a_day_that_goes_on(store: OracleStore) -> None:
    iban = add_account(days_ago=0)

    assert await missing_days(store, iban) == []
    with pytest.raises(PermanentError, match="BO-0003"):
        await store.publish_statement(Statement(iban, bank_day(0), 0, 0, ()), "<Document/>")


async def test_statements_do_not_wait_for_a_lock_on_the_payments(store: OracleStore) -> None:
    iban = add_account(days_ago=1)
    with owner_connection() as other, other.cursor() as cursor:
        cursor.execute("LOCK TABLE documents IN EXCLUSIVE MODE WAIT 60")

        assert await missing_days(store, iban) == [bank_day(1)]
        await store.publish_statement(Statement(iban, bank_day(1), 0, 0, ()), "<Document/>")

        other.rollback()
    assert await missing_days(store, iban) == []


async def test_monitoring_sees_a_statement_that_is_missing(store: OracleStore) -> None:
    add_account(days_ago=3)

    with owner_connection() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT waiting, oldest_seconds FROM workflow_backlog WHERE stage = 'STATEMENT'")
        ((waiting, oldest_seconds),) = cursor.fetchall()

    assert waiting >= 3
    # The day before yesterday's yesterday ended two days ago at least.
    assert oldest_seconds >= 2 * 86_400

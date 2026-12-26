"""Adapter for the Business Online database: reads documents, claims outbox events, records decisions
and postings through the bo_processing package and statements through bo_statements, as the bo_b2 user."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import oracledb

from b2side.contracts import (
    STATUS_AFTER,
    Decision,
    Document,
    DocumentStatus,
    EventType,
    OutboxEvent,
    Posting,
    Statement,
)
from b2side.errors import PermanentError, StoreUnavailableError, UnknownDocumentError

LOG = logging.getLogger(__name__)

_LOAD = """
    SELECT id, payer_iban, payee_iban, payee_name, payee_tax_id, amount_minor, purpose, status, created_at
      FROM documents
     WHERE id = :id"""
_DECIDE = "BEGIN bo_processing.decide(:id, :status, :rule_id, :reason); END;"
_RECORD_POSTING = "BEGIN bo_processing.record_posting(:id, :status, :reference, :reason); END;"
# The CASE expression matches the function-based index document_events_pending, which holds only
# unpublished rows. FETCH FIRST cannot be combined with FOR UPDATE, so the batch size is applied
# by fetching at most that many rows: SKIP LOCKED locks rows as they are fetched.
_CLAIM = """
    SELECT id, document_id, event_type
      FROM document_events
     WHERE CASE WHEN published_at IS NULL THEN id END IS NOT NULL
     ORDER BY CASE WHEN published_at IS NULL THEN id END
       FOR UPDATE SKIP LOCKED"""
_MARK = "UPDATE document_events SET published_at = SYSTIMESTAMP WHERE id = :id"
# RabbitMQ has confirmed the event, and its document still waits for the answer. The second condition
# doubles the time after each attempt: while the worker is down, a day adds nine messages for a payment
# instead of hundreds.
_UNANSWERED = """
    SELECT e.id, e.document_id, e.event_type
      FROM documents d
      JOIN document_events e ON e.document_id = d.id
     WHERE d.status IN ('SUBMITTED', 'ACCEPTED')
       AND e.event_type = DECODE(d.status, 'SUBMITTED', 'document.submitted', 'document.accepted')
       AND e.published_at < SYSTIMESTAMP - NUMTODSINTERVAL(:after_s, 'SECOND')
       AND SYSTIMESTAMP - e.published_at > e.published_at - e.created_at
       FOR UPDATE OF e.published_at SKIP LOCKED"""
_REOPEN = "UPDATE document_events SET published_at = NULL WHERE id = :id"
_MISSING_STATEMENTS = "SELECT iban, business_day FROM missing_statements ORDER BY business_day, iban"
_PUBLISH_STATEMENT = """
    BEGIN bo_statements.publish(:iban, :day, :opening_minor, :closing_minor, :entries, :content); END;"""

_UNKNOWN_DOCUMENT = 20001
_APPLICATION_ERRORS = range(20000, 21000)


def _code(error: oracledb.Error) -> int:
    detail = error.args[0] if error.args else None
    return int(getattr(detail, "code", 0) or 0)


def _said(error: oracledb.Error) -> str:
    """Everything that Oracle says about an error, in one line. What failed comes first, and the file or the
    object that it is about often only after that."""
    lines = str(error).splitlines()
    return " ".join(line for line in lines if not line.startswith(("ORA-06512", "Help:")))


def _translate(error: oracledb.Error, document_id: int | None = None) -> Exception:
    """BO- application errors are about the data and will not change on retry; everything else
    (network, listener, locked account, missing grant) is treated as an outage to wait out."""
    code = _code(error)
    if code == _UNKNOWN_DOCUMENT and document_id is not None:
        return UnknownDocumentError(document_id)
    if code in _APPLICATION_ERRORS:
        return PermanentError(_said(error))
    return StoreUnavailableError(f"database call failed: {_said(error)}")


def _events(rows: Sequence[tuple[Any, ...]]) -> list[OutboxEvent]:
    return [OutboxEvent(id=r[0], document_id=r[1], event_type=EventType(r[2])) for r in rows]


@dataclass
class _Claimed:
    events: Sequence[OutboxEvent]
    published: list[int] = field(default_factory=list)

    def mark_published(self, event_id: int) -> None:
        self.published.append(event_id)


class OracleStore:
    def __init__(self, pool: oracledb.AsyncConnectionPool, schema: str) -> None:
        self._pool = pool
        self._schema = schema

    @classmethod
    def open(cls, dsn: str, user: str, password: str, schema: str, pool_max: int) -> OracleStore:
        pool = oracledb.create_pool_async(
            user=user, password=password, dsn=dsn, min=1, max=pool_max, increment=1, ping_interval=30
        )
        return cls(pool, schema)

    async def close(self) -> None:
        await self._pool.close(force=True)

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[oracledb.AsyncConnection]:
        try:
            async with self._pool.acquire() as connection:
                # Applied with the next round trip; the same as ALTER SESSION SET CURRENT_SCHEMA.
                connection.current_schema = self._schema
                yield connection
        except oracledb.Error as e:
            raise _translate(e) from e

    async def ping(self) -> bool:
        try:
            async with self._connection() as connection:
                await connection.ping()
        except StoreUnavailableError:
            return False
        return True

    async def load_document(self, document_id: int) -> Document | None:
        async with self._connection() as connection:
            cursor = connection.cursor()
            await cursor.execute(_LOAD, id=document_id)
            row = await cursor.fetchone()
        if row is None:
            return None
        return Document(
            id=row[0],
            payer_iban=row[1],
            payee_iban=row[2],
            payee_name=row[3],
            payee_tax_id=row[4],
            amount_minor=int(row[5]),
            purpose=row[6],
            status=DocumentStatus(row[7]),
            created_at=row[8],
        )

    async def record_decision(self, document_id: int, decision: Decision) -> None:
        await self._call(
            _DECIDE,
            document_id,
            id=document_id,
            status=STATUS_AFTER[decision.action].value,
            rule_id=decision.rule_id,
            reason=decision.reason,
        )

    async def record_posting(self, document_id: int, posting: Posting) -> None:
        status = DocumentStatus.POSTED if posting.posted else DocumentStatus.FAILED
        await self._call(
            _RECORD_POSTING,
            document_id,
            id=document_id,
            status=status.value,
            reference=posting.reference,
            reason=posting.reason,
        )

    async def _call(self, plsql: str, document_id: int, **binds: object) -> None:
        async with self._connection() as connection:
            try:
                await connection.cursor().execute(plsql, binds)
                await connection.commit()
            except oracledb.Error as e:
                raise _translate(e, document_id) from e

    async def reopen_unanswered(self, after_s: float) -> Sequence[OutboxEvent]:
        async with self._connection() as connection:
            try:
                cursor = connection.cursor()
                await cursor.execute(_UNANSWERED, after_s=after_s)
                events = _events(await cursor.fetchall())
                if events:
                    await cursor.executemany(_REOPEN, [{"id": event.id} for event in events])
                await connection.commit()
            except oracledb.Error as e:
                await connection.rollback()
                raise _translate(e) from e
        return events

    async def missing_statements(self) -> Sequence[tuple[str, date]]:
        async with self._connection() as connection:
            cursor = connection.cursor()
            await cursor.execute(_MISSING_STATEMENTS)
            return [(iban, business_day.date()) for iban, business_day in await cursor.fetchall()]

    async def publish_statement(self, statement: Statement, content: str) -> None:
        async with self._connection() as connection:
            try:
                cursor = connection.cursor()
                # Without it a text of over 32767 bytes would not go into a parameter of PL/SQL.
                cursor.setinputsizes(content=oracledb.DB_TYPE_CLOB)
                await cursor.execute(
                    _PUBLISH_STATEMENT,
                    iban=statement.iban,
                    day=statement.day,
                    opening_minor=statement.opening_minor,
                    closing_minor=statement.closing_minor,
                    entries=len(statement.entries),
                    content=content,
                )
                await connection.commit()
            except oracledb.Error as e:
                raise _translate(e) from e

    @asynccontextmanager
    async def pending(self, limit: int) -> AsyncIterator[_Claimed]:
        async with self._connection() as connection:
            try:
                cursor = connection.cursor()
                cursor.arraysize = limit
                cursor.prefetchrows = limit
                await cursor.execute(_CLAIM)
                rows = await cursor.fetchmany(limit)
            except oracledb.Error as e:
                raise _translate(e) from e
            claimed = _Claimed(_events(rows))
            try:
                yield claimed
                if claimed.published:
                    await connection.cursor().executemany(
                        _MARK, [{"id": event_id} for event_id in claimed.published]
                    )
                await connection.commit()
            except oracledb.Error as e:
                await connection.rollback()
                raise _translate(e) from e
            except BaseException:
                await connection.rollback()
                raise

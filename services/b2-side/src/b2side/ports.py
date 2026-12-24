"""What the relay and the worker need from the outside world. The adapters in oracle_store,
broker, consul_rules and cbs_client implement these; the tests use fakes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from b2side.contracts import Decision, Document, OutboxEvent, Posting
from b2side.rules import RuleSet


class DocumentStore(Protocol):
    async def load_document(self, document_id: int) -> Document | None: ...

    async def record_decision(self, document_id: int, decision: Decision) -> None: ...

    async def record_posting(self, document_id: int, posting: Posting) -> None: ...


class PendingEvents(Protocol):
    """Outbox rows locked for this relay until the batch ends."""

    @property
    def events(self) -> Sequence[OutboxEvent]: ...

    def mark_published(self, event_id: int) -> None: ...


class Outbox(Protocol):
    def pending(self, limit: int) -> AbstractAsyncContextManager[PendingEvents]:
        """Locks up to limit unpublished events; leaving the block commits the ones marked published."""
        ...

    async def reopen_unanswered(self, after_s: float) -> Sequence[OutboxEvent]:
        """Makes events pending again whose document has not moved since they were published, and returns
        them. That is after_s seconds at first, and then twice as long each time."""
        ...


class EventPublisher(Protocol):
    async def publish(self, routing_key: str, body: bytes, message_id: str) -> None:
        """Returns once RabbitMQ confirmed the message; raises BrokerUnavailableError otherwise."""
        ...


class RulesSource(Protocol):
    def current(self) -> RuleSet: ...


class CoreBanking(Protocol):
    async def post(self, document: Document) -> Posting: ...


class Delivery(Protocol):
    """The parts of an AMQP delivery the consumer uses; aio-pika's incoming message fits it."""

    @property
    def body(self) -> bytes: ...

    @property
    def headers(self) -> Mapping[str, object] | None: ...

    async def ack(self) -> None: ...

    async def reject(self, *, requeue: bool = False) -> None: ...

    async def nack(self, *, requeue: bool = True) -> None: ...

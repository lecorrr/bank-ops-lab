"""In-memory stand-ins for the ports; each records what it was asked to do."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace

from b2side.contracts import STATUS_AFTER, Decision, Document, DocumentStatus, OutboxEvent, Posting
from b2side.errors import BrokerUnavailableError
from b2side.rules import RuleSet


@dataclass
class FakeStore:
    documents: dict[int, Document] = field(default_factory=dict)
    decisions: list[tuple[int, Decision]] = field(default_factory=list)
    postings: list[tuple[int, Posting]] = field(default_factory=list)
    failures: list[Exception] = field(default_factory=list)

    def _maybe_fail(self) -> None:
        if self.failures:
            raise self.failures.pop(0)

    async def load_document(self, document_id: int) -> Document | None:
        self._maybe_fail()
        return self.documents.get(document_id)

    async def record_decision(self, document_id: int, decision: Decision) -> None:
        self._maybe_fail()
        self.decisions.append((document_id, decision))
        self.documents[document_id] = replace(
            self.documents[document_id], status=STATUS_AFTER[decision.action]
        )

    async def record_posting(self, document_id: int, posting: Posting) -> None:
        self._maybe_fail()
        self.postings.append((document_id, posting))
        status = DocumentStatus.POSTED if posting.posted else DocumentStatus.FAILED
        self.documents[document_id] = replace(self.documents[document_id], status=status)


@dataclass
class FakeRules:
    rule_set: RuleSet

    def current(self) -> RuleSet:
        return self.rule_set


@dataclass
class FakeCoreBanking:
    answers: list[Posting | Exception] = field(default_factory=list)
    posted: list[int] = field(default_factory=list)

    async def post(self, document: Document) -> Posting:
        self.posted.append(document.id)
        answer = (
            self.answers.pop(0)
            if self.answers
            else Posting(posted=True, reference=f"CBS-{document.id}", reason=None)
        )
        if isinstance(answer, Exception):
            raise answer
        return answer


@dataclass
class FakeDelivery:
    body: bytes
    headers: Mapping[str, object] | None = None
    outcome: str | None = None

    async def ack(self) -> None:
        self.outcome = "ack"

    async def reject(self, *, requeue: bool = False) -> None:
        self.outcome = f"reject(requeue={requeue})"

    async def nack(self, *, requeue: bool = True) -> None:
        self.outcome = f"nack(requeue={requeue})"


@dataclass
class FakeOutbox:
    pending_events: list[OutboxEvent] = field(default_factory=list)
    committed: list[int] = field(default_factory=list)
    #: Published before, and nothing has come of it.
    unanswered: list[OutboxEvent] = field(default_factory=list)
    asked_after_s: list[float] = field(default_factory=list)
    failures: list[Exception] = field(default_factory=list)

    async def reopen_unanswered(self, after_s: float) -> Sequence[OutboxEvent]:
        self.asked_after_s.append(after_s)
        if self.failures:
            raise self.failures.pop(0)
        reopened, self.unanswered = self.unanswered, []
        self.pending_events.extend(reopened)
        return reopened

    @asynccontextmanager
    async def pending(self, limit: int) -> AsyncIterator[_Batch]:
        batch = _Batch(self.pending_events[:limit])
        yield batch
        self.committed.extend(batch.published)
        self.pending_events = [e for e in self.pending_events if e.id not in batch.published]


@dataclass
class _Batch:
    events: Sequence[OutboxEvent]
    published: list[int] = field(default_factory=list)

    def mark_published(self, event_id: int) -> None:
        self.published.append(event_id)


@dataclass
class FakePublisher:
    fail_on_call: int | None = None
    calls: int = 0
    sent: list[tuple[str, bytes, str]] = field(default_factory=list)

    async def publish(self, routing_key: str, body: bytes, message_id: str) -> None:
        self.calls += 1
        if self.calls == self.fail_on_call:
            raise BrokerUnavailableError("not confirmed")
        self.sent.append((routing_key, body, message_id))

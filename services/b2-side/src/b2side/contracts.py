"""Values shared by the B2-side modules.

Amounts are kopiykas. Times are timezone-aware. Statuses and event types are spelled exactly as
the Business Online schema spells them.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final


class Action(enum.StrEnum):
    """What a rule decides for an uploaded document."""

    ACCEPT = "ACCEPT"
    MANUAL = "MANUAL"
    REJECT = "REJECT"


class DocumentStatus(enum.StrEnum):
    SUBMITTED = "SUBMITTED"
    MANUAL = "MANUAL"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    POSTED = "POSTED"
    FAILED = "FAILED"


#: The status a decision moves a SUBMITTED document to.
STATUS_AFTER: Final[dict[Action, DocumentStatus]] = {
    Action.ACCEPT: DocumentStatus.ACCEPTED,
    Action.MANUAL: DocumentStatus.MANUAL,
    Action.REJECT: DocumentStatus.REJECTED,
}


class EventType(enum.StrEnum):
    """Outbox event types; also the RabbitMQ routing keys."""

    SUBMITTED = "document.submitted"
    ACCEPTED = "document.accepted"


@dataclass(frozen=True, slots=True)
class Document:
    id: int
    payer_iban: str
    payee_iban: str
    payee_name: str
    payee_tax_id: str
    amount_minor: int
    purpose: str
    status: DocumentStatus
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Decision:
    action: Action
    rule_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    id: int
    document_id: int
    event_type: EventType


@dataclass(frozen=True, slots=True)
class Posting:
    """The core banking answer: posted with a reference, or refused with a reason."""

    posted: bool
    reference: str | None
    reason: str | None


class Direction(enum.StrEnum):
    """What an entry does to the account, in ISO 20022's words."""

    DEBIT = "DBIT"
    CREDIT = "CRDT"


@dataclass(frozen=True, slots=True)
class Entry:
    """Something that the core banking system has booked on an account."""

    reference: str
    direction: Direction
    amount_minor: int
    counterparty_iban: str
    counterparty_name: str | None
    counterparty_tax_id: str | None
    purpose: str
    booked_at: datetime


@dataclass(frozen=True, slots=True)
class Statement:
    """Everything that happened on an account on one of the bank's days, and the balance around it."""

    iban: str
    day: date
    opening_minor: int
    closing_minor: int
    entries: tuple[Entry, ...]

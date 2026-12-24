"""The JSON events the relay publishes and the worker consumes. They carry ids only: the worker
reads the document from the database, so no account numbers or names travel through RabbitMQ."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from b2side.contracts import EventType, OutboxEvent
from b2side.errors import MessageError

Environment = Literal["test", "prod"]


class EventMessage(BaseModel):
    # A sender that is one version ahead may say more than this one knows, and what this one needs is there.
    model_config = ConfigDict(extra="allow", frozen=True)

    event_id: int = Field(gt=0)
    event_type: EventType
    document_id: int = Field(gt=0)
    environment: Environment

    @property
    def unknown_fields(self) -> list[str]:
        return sorted(self.model_extra or {})


def encode(event: OutboxEvent, environment: Environment) -> bytes:
    message = EventMessage(
        event_id=event.id,
        event_type=event.event_type,
        document_id=event.document_id,
        environment=environment,
    )
    return message.model_dump_json().encode()


def decode(body: bytes) -> EventMessage:
    try:
        return EventMessage.model_validate_json(body)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(map(str, err['loc'])) or 'body'}: {err['msg']}" for err in e.errors()
        )
        raise MessageError(f"not a Business Online event: {problems}") from e


def message_id(event: OutboxEvent, environment: Environment) -> str:
    """Stable per event, so a duplicate publish can be recognised in RabbitMQ's management UI."""
    return f"bo-{environment}-event-{event.id}"


def preview(body: bytes, limit: int = 200) -> str:
    """A short printable form of a body for logs; bodies hold ids, never customer data."""
    text = body[:limit].decode("utf-8", errors="replace")
    return json.dumps(text)

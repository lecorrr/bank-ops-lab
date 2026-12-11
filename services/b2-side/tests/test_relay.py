from __future__ import annotations

import asyncio
import json

import pytest

from b2side.contracts import EventType, OutboxEvent
from b2side.errors import BrokerUnavailableError
from b2side.metrics import Metrics
from b2side.relay import Relay
from tests.fakes import FakeOutbox, FakePublisher


def events(count: int) -> list[OutboxEvent]:
    return [
        OutboxEvent(id=i, document_id=100 + i, event_type=EventType.SUBMITTED) for i in range(1, count + 1)
    ]


async def test_events_are_published_and_marked_in_order(metrics: Metrics) -> None:
    outbox = FakeOutbox(events(3))
    publisher = FakePublisher()

    published = await Relay(outbox, publisher, "prod", batch_size=50, metrics=metrics).publish_pending()

    assert published == 3
    assert outbox.committed == [1, 2, 3]
    assert [(key, message_id) for key, _, message_id in publisher.sent] == [
        ("document.submitted", "bo-prod-event-1"),
        ("document.submitted", "bo-prod-event-2"),
        ("document.submitted", "bo-prod-event-3"),
    ]
    assert json.loads(publisher.sent[0][1]) == {
        "event_id": 1,
        "event_type": "document.submitted",
        "document_id": 101,
        "environment": "prod",
    }


async def test_a_batch_takes_at_most_the_batch_size(metrics: Metrics) -> None:
    outbox = FakeOutbox(events(5))

    assert await Relay(outbox, FakePublisher(), "prod", batch_size=2, metrics=metrics).publish_pending() == 2
    assert [e.id for e in outbox.pending_events] == [3, 4, 5]


async def test_an_unconfirmed_publish_keeps_it_and_later_events_pending(metrics: Metrics) -> None:
    outbox = FakeOutbox(events(4))
    relay = Relay(outbox, FakePublisher(fail_on_call=3), "prod", batch_size=50, metrics=metrics)

    with pytest.raises(BrokerUnavailableError):
        await relay.publish_pending()

    assert outbox.committed == [1, 2]
    assert [e.id for e in outbox.pending_events] == [3, 4]
    assert metrics.outbox_published._value.get() == 2


async def test_run_keeps_going_after_a_failed_round_and_stops_on_request(metrics: Metrics) -> None:
    outbox = FakeOutbox(events(1))
    publisher = FakePublisher(fail_on_call=1)
    stop = asyncio.Event()
    relay = Relay(outbox, publisher, "test", batch_size=50, metrics=metrics)

    task = asyncio.create_task(relay.run(interval_s=0.01, stop=stop))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 1)

    assert outbox.committed == [1]
    assert metrics.relay_failures.labels(kind="broker")._value.get() == 1

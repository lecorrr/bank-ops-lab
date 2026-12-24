from __future__ import annotations

import asyncio
import json

import pytest

from b2side import relay as relay_module
from b2side.contracts import EventType, OutboxEvent
from b2side.errors import BrokerUnavailableError, StoreUnavailableError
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

    task = asyncio.create_task(relay.run(interval_s=0.01, reopen_after_s=180, stop=stop))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 1)

    assert outbox.committed == [1]
    assert metrics.relay_failures.labels(kind="broker")._value.get() == 1


async def run_for(relay: Relay, seconds: float) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(relay.run(interval_s=0.01, reopen_after_s=180, stop=stop))
    await asyncio.sleep(seconds)
    stop.set()
    await asyncio.wait_for(task, 1)


async def test_the_event_of_a_document_that_does_not_move_is_published_again(
    metrics: Metrics, caplog: pytest.LogCaptureFixture
) -> None:
    outbox = FakeOutbox(unanswered=events(1))
    publisher = FakePublisher()

    await run_for(Relay(outbox, publisher, "test", batch_size=50, metrics=metrics), 0.05)

    # The same id as the first time, so RabbitMQ's page shows that it is no new event.
    assert [message_id for _, _, message_id in publisher.sent] == ["bo-test-event-1"]
    assert "document 101 has not moved since event 1 (document.submitted) was published" in caplog.text
    assert metrics.outbox_reopened._value.get() == 1
    # Many rounds in that time, and one look.
    assert outbox.asked_after_s == [180]


async def test_the_relay_looks_again_after_a_while(metrics: Metrics, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(relay_module, "REOPEN_EVERY_S", 0.02)
    outbox = FakeOutbox(events(1), failures=[StoreUnavailableError("down")])
    publisher = FakePublisher()

    await run_for(Relay(outbox, publisher, "test", batch_size=50, metrics=metrics), 0.2)

    # A look that failed is a failed round like any other, and the next one makes up for it.
    assert metrics.relay_failures.labels(kind="database")._value.get() == 1
    assert len(outbox.asked_after_s) > 2
    assert outbox.committed == [1]

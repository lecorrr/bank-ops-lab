from __future__ import annotations

import asyncio

import pytest

from b2side.consumer import Consumer, backoff_s
from b2side.errors import CbsUnavailableError, PermanentError, StoreUnavailableError
from b2side.metrics import Metrics
from tests.fakes import FakeDelivery


def event(document_id: int = 7, environment: str = "test", event_type: str = "document.submitted") -> bytes:
    return (
        f'{{"event_id": 1, "event_type": "{event_type}", "document_id": {document_id}, '
        f'"environment": "{environment}"}}'
    ).encode()


class Script:
    """A handler that raises the given errors in turn, then succeeds."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls: list[int] = []

    async def __call__(self, document_id: int) -> str:
        self.calls.append(document_id)
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


def consumer(
    handler: Script, metrics: Metrics, stop: asyncio.Event | None = None
) -> tuple[Consumer, list[float]]:
    slept: list[float] = []

    async def sleep(delay: float) -> None:
        slept.append(delay)

    return Consumer("b2.submitted", handler, "test", metrics, stop or asyncio.Event(), sleep=sleep), slept


async def test_a_handled_message_is_acknowledged(metrics: Metrics) -> None:
    handler = Script()
    delivery = FakeDelivery(event())
    run, _ = consumer(handler, metrics)

    await run(delivery)

    assert (handler.calls, delivery.outcome) == ([7], "ack")


async def test_a_field_that_a_newer_sender_adds_does_not_stop_a_payment(
    metrics: Metrics, caplog: pytest.LogCaptureFixture
) -> None:
    handler = Script()
    delivery = FakeDelivery(event()[:-1] + b', "priority": "HIGH"}')
    run, _ = consumer(handler, metrics)

    await run(delivery)

    assert (handler.calls, delivery.outcome) == ([7], "ack")
    assert "document 7: the message has fields that this version does not know: priority" in caplog.text
    assert "HIGH" not in caplog.text


@pytest.mark.parametrize(
    "body",
    [b"not json", b'{"event_id": 1}', event(environment="prod"), event(document_id=0), event(event_type="x")],
    ids=["garbage", "incomplete", "other-environment", "bad-id", "unknown-type"],
)
async def test_a_malformed_message_is_dead_lettered_without_calling_the_handler(
    body: bytes, metrics: Metrics
) -> None:
    handler = Script()
    delivery = FakeDelivery(body)
    run, _ = consumer(handler, metrics)

    await run(delivery)

    assert handler.calls == []
    assert delivery.outcome == "reject(requeue=False)"
    assert metrics.message_failures.labels(queue="b2.submitted", kind="bad-message")._value.get() == 1


async def test_a_permanent_error_dead_letters_the_message(metrics: Metrics) -> None:
    delivery = FakeDelivery(event())
    run, _ = consumer(Script(PermanentError("document 7 is MANUAL, not ACCEPTED")), metrics)

    await run(delivery)

    assert delivery.outcome == "reject(requeue=False)"


async def test_a_transient_error_is_retried_in_place_with_growing_pauses(metrics: Metrics) -> None:
    handler = Script(
        StoreUnavailableError("down"), CbsUnavailableError("slow"), StoreUnavailableError("down")
    )
    delivery = FakeDelivery(event())
    run, slept = consumer(handler, metrics)

    await run(delivery)

    assert handler.calls == [7, 7, 7, 7]
    assert slept == [1.0, 2.0, 4.0]
    assert delivery.outcome == "ack"


async def test_a_transient_error_during_shutdown_leaves_the_message_for_redelivery(metrics: Metrics) -> None:
    stop = asyncio.Event()
    stop.set()
    delivery = FakeDelivery(event())
    run, slept = consumer(Script(StoreUnavailableError("down")), metrics, stop)

    await run(delivery)

    assert (delivery.outcome, slept) == (None, [])


async def test_an_unexpected_error_requeues_so_the_delivery_limit_catches_a_bug(metrics: Metrics) -> None:
    delivery = FakeDelivery(event())
    run, _ = consumer(Script(KeyError("bug")), metrics)

    await run(delivery)

    assert delivery.outcome == "nack(requeue=True)"
    assert metrics.message_failures.labels(queue="b2.submitted", kind="unexpected")._value.get() == 1


@pytest.mark.parametrize(("attempt", "delay"), [(1, 1.0), (2, 2.0), (5, 16.0), (6, 30.0), (60, 30.0)])
def test_backoff_doubles_up_to_thirty_seconds(attempt: int, delay: float) -> None:
    assert backoff_s(attempt) == delay

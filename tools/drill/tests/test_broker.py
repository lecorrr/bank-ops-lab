from __future__ import annotations

import json

import httpx
import pytest

from bodrill.broker import DEAD_LETTERS, Broker
from bodrill.errors import DrillError


def broker(answer: httpx.Response | Exception, seen: list[httpx.Request] | None = None) -> Broker:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return Broker("http://127.0.0.1:15673", "bo/test", "admin", "pw", httpx.MockTransport(handle))


def test_a_message_goes_where_the_relay_puts_its_own() -> None:
    seen: list[httpx.Request] = []
    broker(httpx.Response(200, json={"routed": True}), seen).publish(
        "document.submitted", '{"a":1}', "bo-test-event-7"
    )

    (request,) = seen
    assert str(request.url) == "http://127.0.0.1:15673/api/exchanges/bo%2Ftest/bo.documents/publish"
    sent = json.loads(request.content)
    assert (sent["routing_key"], sent["payload"]) == ("document.submitted", '{"a":1}')
    assert sent["properties"] == {
        "delivery_mode": 2,
        "content_type": "application/json",
        "message_id": "bo-test-event-7",
    }


def test_a_message_that_no_queue_takes_is_an_error() -> None:
    with pytest.raises(DrillError, match=r"no queue for document\.submitted"):
        broker(httpx.Response(200, json={"routed": False})).publish("document.submitted", "{}", "x")


def test_a_queue_that_was_never_counted_is_empty() -> None:
    assert broker(httpx.Response(200, json={"messages": 3})).waiting(DEAD_LETTERS) == 3
    assert broker(httpx.Response(200, json={})).waiting(DEAD_LETTERS) == 0


def test_a_purge_names_the_queue() -> None:
    seen: list[httpx.Request] = []
    broker(httpx.Response(204), seen).purge(DEAD_LETTERS)

    assert (seen[0].method, seen[0].url.raw_path) == (
        "DELETE",
        b"/api/queues/bo%2Ftest/b2.dead-letter/contents",
    )


def test_an_error_says_what_was_asked() -> None:
    with pytest.raises(DrillError, match=r"RabbitMQ answers 401 to GET /queues/bo%2Ftest/b2\.dead-letter"):
        broker(httpx.Response(401)).waiting(DEAD_LETTERS)
    with pytest.raises(DrillError, match=r"RabbitMQ does not answer: refused"):
        broker(httpx.ConnectError("refused")).waiting(DEAD_LETTERS)

"""Against a real management API, in a virtual host of its own with the exchanges, the queues and the policy
that Ansible declares."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator

import httpx
import pytest
import yaml

from bodrill.broker import DEAD_LETTERS, Broker
from bodrill.lab import REPO

from .conftest import required_env

ROLE = REPO / "infra/ansible/roles/rabbitmq_cluster/defaults/main.yml"


@pytest.fixture
def api() -> Iterator[httpx.Client]:
    address = f"{required_env('TEST_RABBITMQ_API')}/api"
    with httpx.Client(base_url=address, auth=("guest", "guest"), trust_env=False) as client:
        yield client


@pytest.fixture
def vhost(api: httpx.Client) -> Iterator[str]:
    name = f"drill-{uuid.uuid4().hex[:8]}"
    lab = yaml.safe_load(ROLE.read_text(encoding="utf-8"))

    def declare(path: str, body: dict[str, object]) -> None:
        api.put(path, json=body).raise_for_status()

    declare(f"/vhosts/{name}", {})
    declare(f"/permissions/{name}/guest", {"configure": ".*", "write": ".*", "read": ".*"})
    for exchange in lab["rabbitmq_cluster_exchanges"]:
        declare(f"/exchanges/{name}/{exchange}", {"type": "topic", "durable": True})
    for queue in lab["rabbitmq_cluster_queues"]:
        declare(f"/queues/{name}/{queue}", {"durable": True, "arguments": {"x-queue-type": "quorum"}})
    for binding in lab["rabbitmq_cluster_bindings"]:
        path = f"/bindings/{name}/e/{binding['exchange']}/q/{binding['queue']}"
        api.post(path, json={"routing_key": binding["routing_key"]}).raise_for_status()
    declare(f"/policies/{name}/b2-queues", lab["rabbitmq_cluster_queue_policy"])
    yield name
    api.delete(f"/vhosts/{name}")


def eventually(broker: Broker, count: int) -> bool:
    """RabbitMQ counts the messages of its queues every five seconds."""
    deadline = time.monotonic() + 30
    while broker.waiting(DEAD_LETTERS) != count:
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


def test_a_refused_message_waits_in_the_dead_letter_queue(api: httpx.Client, vhost: str) -> None:
    broker = Broker(required_env("TEST_RABBITMQ_API"), vhost, "guest", "guest")
    broker.publish("document.submitted", '{"event_id":1}', "bo-test-event-1")

    # Refuses it, as the worker does with what it cannot read.
    answer = api.post(
        f"/queues/{vhost}/b2.submitted/get",
        json={"count": 1, "ackmode": "reject_requeue_false", "encoding": "auto"},
    )
    (message,) = answer.raise_for_status().json()
    assert message["payload"] == '{"event_id":1}'
    assert message["properties"]["message_id"] == "bo-test-event-1"
    assert message["properties"]["delivery_mode"] == 2

    assert eventually(broker, 1)
    broker.purge(DEAD_LETTERS)
    assert eventually(broker, 0)

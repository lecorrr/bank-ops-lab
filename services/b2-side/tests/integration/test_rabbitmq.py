from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from collections.abc import AsyncIterator, Callable, Iterator

import aio_pika
import aio_pika.abc
import pytest

from b2side import broker as broker_module
from b2side.broker import RabbitBroker
from b2side.errors import BrokerUnavailableError
from tests.integration.conftest import required_env

pytestmark = pytest.mark.rabbitmq


@pytest.fixture
async def topology() -> AsyncIterator[tuple[str, str, str]]:
    """Declares a throwaway exchange and quorum queue, the way Ansible declares the real ones."""
    url = required_env("TEST_AMQP_URL")
    suffix = uuid.uuid4().hex[:8]
    exchange_name, queue_name = f"it.documents.{suffix}", f"it.submitted.{suffix}"
    connection = await aio_pika.connect(url)
    channel = await connection.channel()
    exchange = await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)
    queue = await channel.declare_queue(queue_name, durable=True, arguments={"x-queue-type": "quorum"})
    await queue.bind(exchange, routing_key="document.submitted")
    yield url, exchange_name, queue_name
    await queue.delete(if_unused=False, if_empty=False)
    await exchange.delete()
    await connection.close()


async def test_a_confirmed_message_reaches_the_quorum_queue(topology: tuple[str, str, str]) -> None:
    url, exchange_name, queue_name = topology
    broker = await RabbitBroker.connect([url], exchange_name, prefetch=5)
    received: asyncio.Queue[aio_pika.abc.AbstractIncomingMessage] = asyncio.Queue()

    async def on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
        await message.ack()
        await received.put(message)

    try:
        cancel = await broker.consume(queue_name, on_message)
        await broker.publish("document.submitted", b'{"event_id": 1}', "bo-test-event-1")
        message = await asyncio.wait_for(received.get(), 10)
        await cancel()
    finally:
        await broker.close()

    assert message.body == b'{"event_id": 1}'
    assert message.message_id == "bo-test-event-1"
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT


async def test_an_unroutable_message_is_not_confirmed(topology: tuple[str, str, str]) -> None:
    url, exchange_name, _ = topology
    broker = await RabbitBroker.connect([url], exchange_name, prefetch=5)
    try:
        with pytest.raises(BrokerUnavailableError, match="not confirmed"):
            await broker.publish("document.unknown", b"{}", "bo-test-event-2")
    finally:
        await broker.close()


def rabbitmqctl(*arguments: str) -> str:
    command = [
        "docker",
        "exec",
        required_env("TEST_RABBITMQ_CONTAINER"),
        "rabbitmqctl",
        "--quiet",
        *arguments,
    ]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout  # noqa: S603


@pytest.fixture
def disk_limit() -> Iterator[int]:
    """The limit that the node has, and has again after the test."""
    before = int(json.loads(rabbitmqctl("status", "--formatter", "json"))["disk_free_limit"])
    yield before
    rabbitmqctl("set_disk_free_limit", str(before))


async def test_a_node_without_room_on_its_disk_takes_no_messages_until_it_has_some(
    topology: tuple[str, str, str],
    disk_limit: int,
    service_log: Callable[[], list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(broker_module, "_PUBLISH_TIMEOUT_S", 1)
    url, exchange_name, queue_name = topology
    broker = await RabbitBroker.connect([url], exchange_name, prefetch=5)
    received: asyncio.Queue[str | None] = asyncio.Queue()

    async def on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
        await message.ack()
        await received.put(message.message_id)

    try:
        await asyncio.to_thread(rabbitmqctl, "set_disk_free_limit", "10000GB")
        # It blocks a connection only when something is published there.
        with pytest.raises(BrokerUnavailableError, match=r"publish of first .* not confirmed"):
            await broker.publish("document.submitted", b"{}", "first")
        for _ in range(3):
            with pytest.raises(BrokerUnavailableError, match="blocked the connection and takes no messages"):
                await broker.publish("document.submitted", b"{}", "again")
        # The runbook looks for these words in the relay's log.
        assert "was blocked by: 'low on disk'" in "\n".join(service_log())
        assert broker.is_connected()

        await asyncio.to_thread(rabbitmqctl, "set_disk_free_limit", str(disk_limit))
        await broker.publish("document.submitted", b"{}", "last")
        await broker.consume(queue_name, on_message)
        # What was sent while nobody read arrives late, and once.
        assert [await asyncio.wait_for(received.get(), 10) for _ in range(2)] == ["first", "last"]
        assert received.empty()
    finally:
        await broker.close()


async def test_a_missing_exchange_stops_startup_and_leaves_no_connection(
    topology: tuple[str, str, str],
) -> None:
    url, _, _ = topology
    before = asyncio.all_tasks()

    with pytest.raises(aio_pika.exceptions.ChannelNotFoundEntity):
        await RabbitBroker.connect([url], "it.does-not-exist", prefetch=5)

    # An open connection has tasks that read from it and send heartbeats.
    assert asyncio.all_tasks() - before == set()


async def test_an_unreachable_node_is_skipped_for_the_next_one(topology: tuple[str, str, str]) -> None:
    url, exchange_name, _ = topology

    broker = await RabbitBroker.connect(["amqp://guest:guest@127.0.0.1:1/", url], exchange_name, prefetch=5)
    await broker.close()

    with pytest.raises(BrokerUnavailableError, match="no RabbitMQ node answered"):
        await RabbitBroker.connect(["amqp://guest:guest@127.0.0.1:1/"], exchange_name, prefetch=5)

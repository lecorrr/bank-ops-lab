from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import aio_pika
import aio_pika.abc
import pytest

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

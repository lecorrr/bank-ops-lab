"""Adapter for RabbitMQ. Exchanges, queues and policies belong to the operations side (Ansible
declares them); the service only checks they exist and fails loudly at startup if they do not."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlsplit

import aio_pika
import aio_pika.abc
import aio_pika.exceptions

from b2side.errors import BrokerUnavailableError

LOG = logging.getLogger(__name__)

_CONNECT_TIMEOUT_S = 10.0
_PUBLISH_TIMEOUT_S = 10.0


def redact(url: str) -> str:
    """host:port/vhost without the credentials, for logs."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.hostname}:{parts.port or 5672}{parts.path or '/'}"


async def _close(connection: aio_pika.abc.AbstractRobustConnection) -> None:
    await connection.close()
    # aio-pika runs its own close callbacks in a task; let them finish before the loop ends.
    await asyncio.sleep(0.05)


class RabbitBroker:
    def __init__(
        self,
        connection: aio_pika.abc.AbstractRobustConnection,
        channel: aio_pika.abc.AbstractRobustChannel,
        exchange: aio_pika.abc.AbstractExchange,
        node: str,
    ) -> None:
        self._connection = connection
        self._channel = channel
        self._exchange = exchange
        self.node = node
        self._lost_since: float | None = None
        connection.close_callbacks.add(self._on_lost)
        connection.reconnect_callbacks.add(self._on_reconnected)

    @classmethod
    async def connect(cls, urls: Sequence[str], exchange_name: str, prefetch: int) -> RabbitBroker:
        """Connects to the first node that answers; aio-pika then reconnects to it on its own."""
        failures: list[str] = []
        for url in urls:
            try:
                connection = await asyncio.wait_for(aio_pika.connect_robust(url), _CONNECT_TIMEOUT_S)
            except (OSError, TimeoutError, aio_pika.exceptions.AMQPError) as e:
                failures.append(f"{redact(url)}: {e!r}")
                LOG.warning("rabbitmq node unreachable: %s", failures[-1])
                continue
            try:
                channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                await channel.set_qos(prefetch_count=prefetch)
                exchange = await channel.get_exchange(exchange_name, ensure=True)
            except BaseException:
                await _close(connection)
                raise
            LOG.info("connected to rabbitmq %s, exchange %s", redact(url), exchange_name)
            return cls(connection, channel, exchange, redact(url))
        raise BrokerUnavailableError("no RabbitMQ node answered: " + "; ".join(failures))

    def _on_lost(self, *_: object) -> None:
        if self._lost_since is None:
            self._lost_since = time.monotonic()
            LOG.warning("rabbitmq connection to %s lost; reconnecting", self.node)

    def _on_reconnected(self, *_: object) -> None:
        LOG.info("rabbitmq connection to %s restored", self.node)
        self._lost_since = None

    def disconnected_for_s(self) -> float:
        """0 while connected; otherwise how long the connection has been gone."""
        return 0.0 if self._lost_since is None else time.monotonic() - self._lost_since

    def is_connected(self) -> bool:
        return not self._connection.is_closed and self._lost_since is None

    async def publish(self, routing_key: str, body: bytes, message_id: str) -> None:
        message = aio_pika.Message(
            body,
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message_id,
        )
        await self._until_rabbitmq_reads()
        try:
            await self._exchange.publish(
                message, routing_key=routing_key, mandatory=True, timeout=_PUBLISH_TIMEOUT_S
            )
        except (TimeoutError, aio_pika.exceptions.AMQPError, aio_pika.exceptions.DeliveryError) as e:
            raise BrokerUnavailableError(
                f"publish of {message_id} to {routing_key} not confirmed: {e!r}"
            ) from e

    async def _until_rabbitmq_reads(self) -> None:
        """Low on disk or on memory, RabbitMQ blocks a connection once it has published. What is sent
        then arrives after the alarm, and every attempt would add a copy."""
        transport = self._connection.transport
        if transport is None or not self.is_connected():
            return  # publishing waits for the reconnect itself
        try:
            await asyncio.wait_for(transport.connection.ready(), _PUBLISH_TIMEOUT_S)
        except TimeoutError as e:
            raise BrokerUnavailableError(
                f"{self.node} has blocked the connection and takes no messages; rabbitmqctl status says why"
            ) from e

    async def consume(
        self, queue_name: str, callback: Callable[[aio_pika.abc.AbstractIncomingMessage], Awaitable[None]]
    ) -> Callable[[], Awaitable[None]]:
        """Starts consuming and returns a coroutine function that cancels the consumer."""
        queue = await self._channel.get_queue(queue_name, ensure=True)
        tag = await queue.consume(callback)
        LOG.info("consuming %s", queue_name)

        async def cancel() -> None:
            await queue.cancel(tag)

        return cancel

    async def close(self) -> None:
        self._connection.close_callbacks.discard(self._on_lost)
        self._connection.reconnect_callbacks.discard(self._on_reconnected)
        await _close(self._connection)

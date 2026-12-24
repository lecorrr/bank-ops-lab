"""Turns AMQP deliveries into worker calls and decides what happens to each message.

* A malformed message or a permanent error is rejected without requeue: the queue's policy
  dead-letters it to b2.dead-letter for a person to look at.
* A transient error (database, core banking or Consul down) is retried here, with capped
  backoff, while the message stays unacknowledged. Requeueing would count against the quorum
  queue's delivery limit and dead-letter good messages during an ordinary outage.
* Anything unexpected is a bug: the message is requeued, and the delivery limit dead-letters it
  if it keeps failing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from b2side import messages
from b2side.errors import MessageError, PermanentError, TransientError
from b2side.messages import Environment
from b2side.metrics import Metrics
from b2side.ports import Delivery

LOG = logging.getLogger(__name__)

Handler = Callable[[int], Awaitable[str]]
Sleep = Callable[[float], Awaitable[None]]

MAX_BACKOFF_S = 30.0


def backoff_s(attempt: int) -> float:
    return min(2.0 ** max(attempt - 1, 0), MAX_BACKOFF_S)


class Consumer:
    def __init__(
        self,
        queue: str,
        handler: Handler,
        environment: Environment,
        metrics: Metrics,
        stop: asyncio.Event,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._queue = queue
        self._handler = handler
        self._environment = environment
        self._metrics = metrics
        self._stop = stop
        self._sleep = sleep

    async def __call__(self, delivery: Delivery) -> None:
        try:
            message = messages.decode(delivery.body)
            if message.environment != self._environment:
                raise MessageError(f"event for {message.environment} arrived in {self._environment}")
        except MessageError as e:
            await self._dead_letter(delivery, "bad-message", f"{e}; body {messages.preview(delivery.body)}")
            return
        if message.unknown_fields:
            LOG.warning(
                "%s: document %d: the message has fields that this version does not know: %s",
                self._queue,
                message.document_id,
                ", ".join(message.unknown_fields),
            )
        await self._handle(delivery, message.document_id)

    async def _handle(self, delivery: Delivery, document_id: int) -> None:
        attempt = 0
        while True:
            attempt += 1
            try:
                outcome = await self._handler(document_id)
            except PermanentError as e:
                await self._dead_letter(delivery, "permanent", f"document {document_id}: {e}")
                return
            except TransientError as e:
                self._metrics.message_failures.labels(queue=self._queue, kind="transient").inc()
                if self._stop.is_set():
                    # Leave it unacknowledged; closing the channel returns it to the queue.
                    return
                delay = backoff_s(attempt)
                LOG.warning(
                    "%s: document %d attempt %d failed (%s); retrying in %.0fs",
                    self._queue,
                    document_id,
                    attempt,
                    e,
                    delay,
                )
                await self._sleep(delay)
                continue
            except Exception:
                # Process boundary for a message: a bug must not stop the consumer.
                self._metrics.message_failures.labels(queue=self._queue, kind="unexpected").inc()
                LOG.exception("%s: document %d failed unexpectedly; requeued", self._queue, document_id)
                await self._sleep(backoff_s(attempt))
                await delivery.nack(requeue=True)
                return
            await delivery.ack()
            LOG.debug("%s: document %d %s", self._queue, document_id, outcome)
            return

    async def _dead_letter(self, delivery: Delivery, kind: str, detail: str) -> None:
        self._metrics.message_failures.labels(queue=self._queue, kind=kind).inc()
        LOG.error("%s: message dead-lettered (%s): %s", self._queue, kind, detail)
        await delivery.reject(requeue=False)

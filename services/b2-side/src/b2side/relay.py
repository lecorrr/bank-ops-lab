"""The outbox relay: hands document events written by the database to RabbitMQ. An event is
marked published only after RabbitMQ confirmed it, so a crash can duplicate a message but never
lose one; the worker is idempotent for that reason."""

from __future__ import annotations

import asyncio
import logging

from b2side import messages
from b2side.errors import BrokerUnavailableError, StoreUnavailableError
from b2side.messages import Environment
from b2side.metrics import Metrics
from b2side.ports import EventPublisher, Outbox

LOG = logging.getLogger(__name__)


class Relay:
    def __init__(
        self,
        outbox: Outbox,
        publisher: EventPublisher,
        environment: Environment,
        batch_size: int,
        metrics: Metrics,
    ) -> None:
        self._outbox = outbox
        self._publisher = publisher
        self._environment = environment
        self._batch_size = batch_size
        self._metrics = metrics

    async def publish_pending(self) -> int:
        """Publishes one batch and returns how many events RabbitMQ confirmed."""
        failure: BrokerUnavailableError | None = None
        published = 0
        async with self._outbox.pending(self._batch_size) as batch:
            for event in batch.events:
                try:
                    await self._publisher.publish(
                        event.event_type.value,
                        messages.encode(event, self._environment),
                        messages.message_id(event, self._environment),
                    )
                except BrokerUnavailableError as e:
                    # Commit what was confirmed; the rest stays pending for the next round.
                    failure = e
                    break
                batch.mark_published(event.id)
                published += 1
        if published:
            self._metrics.outbox_published.inc(published)
        if failure is not None:
            raise failure
        return published

    async def run(self, interval_s: float, stop: asyncio.Event) -> None:
        LOG.info("relay started: batch %d, idle interval %.1fs", self._batch_size, interval_s)
        while not stop.is_set():
            published = 0
            try:
                published = await self.publish_pending()
            except StoreUnavailableError as e:
                self._metrics.relay_failures.labels(kind="database").inc()
                LOG.warning("relay round failed: %s", e)
            except BrokerUnavailableError as e:
                self._metrics.relay_failures.labels(kind="broker").inc()
                LOG.warning("relay round failed: %s", e)
            if published < self._batch_size:
                await _sleep_or_stop(stop, interval_s)
        LOG.info("relay stopped")


async def _sleep_or_stop(stop: asyncio.Event, delay_s: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), delay_s)
    except TimeoutError:
        return

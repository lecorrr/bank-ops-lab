"""The outbox relay: hands document events written by the database to RabbitMQ. An event is
marked published only after RabbitMQ confirmed it, so a crash can duplicate a message but never
lose one; the worker is idempotent for that reason. What gets lost behind RabbitMQ shows in the
database: the document does not move. Its event is then published once more."""

from __future__ import annotations

import asyncio
import logging
import time

from b2side import messages
from b2side.errors import BrokerUnavailableError, StoreUnavailableError
from b2side.messages import Environment
from b2side.metrics import Metrics
from b2side.ports import EventPublisher, Outbox

LOG = logging.getLogger(__name__)

#: How often the relay looks for documents that do not move.
REOPEN_EVERY_S = 30.0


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

    async def reopen_unanswered(self, after_s: float) -> None:
        """Makes the events of documents pending again that have not moved since."""
        for event in await self._outbox.reopen_unanswered(after_s):
            self._metrics.outbox_reopened.inc()
            LOG.warning(
                "document %d has not moved since event %d (%s) was published; publishing it again",
                event.document_id,
                event.id,
                event.event_type.value,
            )

    async def run(self, interval_s: float, reopen_after_s: float, stop: asyncio.Event) -> None:
        LOG.info("relay started: batch %d, idle interval %.1fs", self._batch_size, interval_s)
        look_at = time.monotonic()
        while not stop.is_set():
            published = 0
            try:
                if time.monotonic() >= look_at:
                    await self.reopen_unanswered(reopen_after_s)
                    look_at = time.monotonic() + REOPEN_EVERY_S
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

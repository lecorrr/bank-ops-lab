"""Daily statements: once a day of the bank is over, fetches what the core banking system has booked on
each account, and stores it for the client as a camt.053 document. It asks for whatever is missing, so
days on which the lab was off get their statements as well."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from b2side import camt053
from b2side.errors import PermanentError, TransientError
from b2side.metrics import Metrics
from b2side.ports import StatementSource, StatementStore
from b2side.waiting import sleep_or_stop

LOG = logging.getLogger(__name__)

#: When the database or the core banking system is away, the next attempt comes sooner.
RETRY_S = 60.0


class StatementWriter:
    def __init__(
        self,
        store: StatementStore,
        core_banking: StatementSource,
        clock: Callable[[], datetime],
        metrics: Metrics,
    ) -> None:
        self._store = store
        self._core_banking = core_banking
        self._clock = clock
        self._metrics = metrics

    async def write_missing(self) -> int:
        """Writes every statement that is missing, and returns how many it could write."""
        missing = await self._store.missing_statements()
        self._metrics.statements_missing.set(len(missing))
        written = 0
        for iban, day in missing:
            try:
                statement = await self._core_banking.statement(iban, day)
                await self._store.publish_statement(statement, camt053.build(statement, self._clock()))
            except PermanentError as e:
                # The other accounts get theirs. This one stays missing, which monitoring reports.
                LOG.error("no statement of *%s for %s: %s", iban[-4:], day, e)
                continue
            written += 1
            self._metrics.statements_written.inc()
            self._metrics.statements_missing.dec()
            LOG.info("statement of *%s for %s stored, %d entries", iban[-4:], day, len(statement.entries))
        return written

    async def run(self, every_s: float, stop: asyncio.Event) -> None:
        while not stop.is_set():
            pause = every_s
            try:
                await self.write_missing()
            except TransientError as e:
                LOG.warning("statements have to wait: %s", e)
                pause = min(RETRY_S, every_s)
            await sleep_or_stop(stop, pause)

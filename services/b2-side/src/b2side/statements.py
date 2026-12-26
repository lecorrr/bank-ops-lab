"""Daily statements: once a day of the bank is over, fetches what the core banking system has booked on
each account, and stores it for the client as a camt.053 document. It asks for whatever is missing, so
days on which the lab was off get their statements as well."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime

from b2side import camt053
from b2side.errors import PermanentError, TransientError
from b2side.metrics import Metrics
from b2side.ports import StatementSource, StatementStore
from b2side.waiting import sleep_or_stop

LOG = logging.getLogger(__name__)

#: When a statement has to wait for the database or the core banking system, the next attempt comes sooner.
RETRY_S = 60.0
#: The reason may lie in one statement, such as a very long one, so the next is tried all the same. When this
#: many in a row have to wait, it does not lie in them.
GIVE_UP_AFTER = 3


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
        #: What had to wait the last time. It comes last the next time, so it is never in the way of the rest.
        self._waited: set[tuple[str, date]] = set()

    async def write_missing(self) -> bool:
        """Writes every statement that is missing, and says whether some have to wait for a better moment."""
        missing = sorted(await self._store.missing_statements(), key=self._waited.__contains__)
        self._metrics.statements_missing.set(len(missing))
        self._waited.clear()
        in_a_row = 0
        for iban, day in missing:
            try:
                statement = await self._core_banking.statement(iban, day)
                await self._store.publish_statement(statement, camt053.build(statement, self._clock()))
            except PermanentError as e:
                # The other accounts get theirs. This one stays missing, which monitoring reports.
                LOG.error("no statement of *%s for %s: %s", iban[-4:], day, e)
                continue
            except TransientError as e:
                LOG.warning("the statement of *%s for %s has to wait: %s", iban[-4:], day, e)
                self._waited.add((iban, day))
                in_a_row += 1
                if in_a_row == GIVE_UP_AFTER:
                    break
                continue
            in_a_row = 0
            self._metrics.statements_written.inc()
            self._metrics.statements_missing.dec()
            LOG.info("statement of *%s for %s stored, %d entries", iban[-4:], day, len(statement.entries))
        return bool(self._waited)

    async def run(self, every_s: float, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                soon = await self.write_missing()
            except TransientError as e:
                LOG.warning("statements have to wait: %s", e)
                soon = True
            await sleep_or_stop(stop, min(RETRY_S, every_s) if soon else every_s)

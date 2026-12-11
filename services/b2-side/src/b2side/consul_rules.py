"""Adapter that keeps the current rule set from Consul KV. The first load must succeed; after
that, a blocking query wakes up on every change, and an invalid new version is refused while the
last good one stays in use."""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from b2side.errors import RulesError, TransientError
from b2side.metrics import Metrics
from b2side.rules import RuleSet, parse_rule_set

LOG = logging.getLogger(__name__)

_WAIT = "55s"
_WATCH_TIMEOUT = httpx.Timeout(70.0, connect=5.0)
_MAX_BACKOFF_S = 30.0
#: A blocking query normally waits up to 55 s; one that returns sooner without a change means
#: Consul is misbehaving, and the watch must not turn into a busy loop against it.
_MIN_POLL_INTERVAL_S = 1.0


class ConsulRules:
    def __init__(
        self,
        client: httpx.AsyncClient,
        key: str,
        token: str,
        metrics: Metrics,
        min_poll_interval_s: float = _MIN_POLL_INTERVAL_S,
    ) -> None:
        self._client = client
        self._min_poll_interval_s = min_poll_interval_s
        self._path = f"/v1/kv/{key}"
        self._headers = {"X-Consul-Token": token}
        self._metrics = metrics
        self._rules: RuleSet | None = None
        self._index = 0

    def current(self) -> RuleSet:
        if self._rules is None:
            raise RulesError("no rule set loaded yet")
        return self._rules

    def is_loaded(self) -> bool:
        return self._rules is not None

    async def load(self) -> None:
        """Loads the rule set once; startup stops here if it is missing or invalid."""
        try:
            response = await self._client.get(self._path, params={"raw": ""}, headers=self._headers)
        except httpx.TransportError as e:
            raise TransientError(f"consul unreachable: {e!r}") from e
        if response.status_code == 404:
            raise RulesError(f"no rule set at consul key {self._path}; publish config/rules first")
        if response.status_code != 200:
            raise TransientError(f"consul answered {response.status_code} for {self._path}")
        self._use(parse_rule_set(response.content), int(response.headers.get("X-Consul-Index", "0")))

    async def watch(self, stop: asyncio.Event) -> None:
        failures = 0
        while not stop.is_set():
            started = time.monotonic()
            try:
                changed = await self._poll()
                failures = 0
            except (httpx.TransportError, TransientError) as e:
                failures += 1
                delay = min(2.0**failures, _MAX_BACKOFF_S)
                LOG.warning("consul watch failed (%s); retrying in %.0fs", e, delay)
                await _sleep_or_stop(stop, delay)
                continue
            if changed is None:
                elapsed = time.monotonic() - started
                if elapsed < self._min_poll_interval_s:
                    await _sleep_or_stop(stop, self._min_poll_interval_s - elapsed)
                continue
            try:
                rules = parse_rule_set(changed[0])
            except RulesError as e:
                self._metrics.rules_rejected.inc()
                LOG.error("new rule set refused, keeping version %s: %s", self.current().version, e)
                self._index = changed[1]
                continue
            self._use(rules, changed[1])

    async def _poll(self) -> tuple[bytes, int] | None:
        """One blocking query: the new value and index when the key changed, else None."""
        response = await self._client.get(
            self._path,
            params={"raw": "", "index": str(self._index), "wait": _WAIT},
            headers=self._headers,
            timeout=_WATCH_TIMEOUT,
        )
        index = int(response.headers.get("X-Consul-Index", "0"))
        if response.status_code == 404:
            if index != self._index:
                LOG.error(
                    "rule set key %s was deleted; keeping version %s", self._path, self.current().version
                )
            self._index = index
            return None
        if response.status_code != 200:
            raise TransientError(f"consul answered {response.status_code}")
        if index < self._index:
            # Consul's index went backwards (e.g. a restored snapshot): start over, as its docs advise.
            self._index = 0
            return None
        if index == self._index:
            return None
        return response.content, index

    def _use(self, rules: RuleSet, index: int) -> None:
        previous = self._rules.version if self._rules else None
        self._rules = rules
        self._index = index
        self._metrics.show_rules_version(rules.version)
        LOG.info("rule set %s in use (previous %s, %d rules)", rules.version, previous, len(rules.rules))


async def _sleep_or_stop(stop: asyncio.Event, delay_s: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), delay_s)
    except TimeoutError:
        return

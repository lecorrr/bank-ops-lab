from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest

from b2side.consul_rules import ConsulRules
from b2side.errors import RulesError, TransientError
from b2side.metrics import Metrics
from tests.test_rules import BASE


def rules_body(version: str) -> bytes:
    return json.dumps({**BASE, "version": version}).encode()


class ScriptedConsul:
    """Answers Consul KV reads from a list of (status, body, index); the last answer repeats."""

    def __init__(self, *answers: tuple[int, bytes, int]) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body, index = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return httpx.Response(status, content=body, headers={"X-Consul-Index": str(index)})


def source(consul: ScriptedConsul, metrics: Metrics) -> ConsulRules:
    http = httpx.AsyncClient(transport=httpx.MockTransport(consul), base_url="http://consul1:8500")
    return ConsulRules(http, "bankops/test/b2/rules", "token-1", metrics, min_poll_interval_s=0.001)


async def test_the_first_load_uses_the_key_and_the_token(metrics: Metrics) -> None:
    consul = ScriptedConsul((200, rules_body("v1"), 10))
    rules = source(consul, metrics)

    await rules.load()

    assert rules.current().version == "v1"
    assert consul.requests[0].url.path == "/v1/kv/bankops/test/b2/rules"
    assert consul.requests[0].headers["X-Consul-Token"] == "token-1"
    assert metrics.rules_version.labels(version="v1")._value.get() == 1


@pytest.mark.parametrize(
    ("answer", "error", "message"),
    [
        ((404, b"", 3), RulesError, "publish config/rules first"),
        ((403, b"ACL not found", 3), TransientError, "403"),
        ((200, b"{}", 3), RulesError, "invalid rule set"),
    ],
    ids=["missing", "forbidden", "invalid"],
)
async def test_startup_fails_without_a_usable_rule_set(
    answer: tuple[int, bytes, int], error: type[Exception], message: str, metrics: Metrics
) -> None:
    rules = source(ScriptedConsul(answer), metrics)

    with pytest.raises(error, match=message):
        await rules.load()
    assert not rules.is_loaded()


async def run_watch_until(rules: ConsulRules, done: Callable[[], bool]) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(rules.watch(stop))
    for _ in range(200):
        if done():
            break
        await asyncio.sleep(0.005)
    stop.set()
    await asyncio.wait_for(task, 1)


async def test_a_new_version_replaces_the_old_one(metrics: Metrics) -> None:
    consul = ScriptedConsul(
        (200, rules_body("v1"), 10), (200, rules_body("v2"), 11), (200, rules_body("v2"), 11)
    )
    rules = source(consul, metrics)
    await rules.load()

    await run_watch_until(rules, lambda: rules.current().version == "v2")

    assert rules.current().version == "v2"
    blocking = consul.requests[1].url.params
    assert (blocking["index"], blocking["wait"]) == ("10", "55s")


async def test_an_invalid_new_version_is_refused_and_the_old_one_kept(metrics: Metrics) -> None:
    consul = ScriptedConsul(
        (200, rules_body("v1"), 10), (200, b'{"version": "broken"}', 11), (200, b"{}", 11)
    )
    rules = source(consul, metrics)
    await rules.load()

    await run_watch_until(rules, lambda: metrics.rules_rejected._value.get() >= 1)

    assert rules.current().version == "v1"
    assert metrics.rules_rejected._value.get() == 1


async def test_a_deleted_key_keeps_the_current_rules(metrics: Metrics) -> None:
    consul = ScriptedConsul((200, rules_body("v1"), 10), (404, b"", 12))
    rules = source(consul, metrics)
    await rules.load()

    await run_watch_until(rules, lambda: len(consul.requests) >= 3)

    assert rules.current().version == "v1"

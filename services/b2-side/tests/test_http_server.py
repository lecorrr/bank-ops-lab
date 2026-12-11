from __future__ import annotations

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from b2side import http_server
from b2side.metrics import Metrics


async def up() -> bool:
    return True


async def down() -> bool:
    return False


async def hangs() -> bool:
    await asyncio.sleep(10)
    return True


async def client_for(checks: dict[str, http_server.Check], live: bool, metrics: Metrics) -> TestClient:  # type: ignore[type-arg]
    app = http_server.build_app("b2-worker", "0.1.0", lambda: live, checks, metrics.registry)
    client: TestClient = TestClient(TestServer(app))  # type: ignore[type-arg]
    await client.start_server()
    return client


async def test_readiness_lists_every_check_and_fails_if_one_is_down(metrics: Metrics) -> None:
    client = await client_for({"database": up, "broker": down}, True, metrics)
    try:
        response = await client.get("/health/ready")
        body = await response.json()
    finally:
        await client.close()

    assert response.status == 503
    assert body["checks"] == {"database": "UP", "broker": "DOWN"}


async def test_a_hanging_check_counts_as_down(metrics: Metrics, monkeypatch: object) -> None:
    http_server._CHECK_TIMEOUT_S = 0.05
    client = await client_for({"database": hangs}, True, metrics)
    try:
        response = await client.get("/health/ready")
    finally:
        await client.close()
        http_server._CHECK_TIMEOUT_S = 3.0

    assert response.status == 503


async def test_liveness_and_metrics(metrics: Metrics) -> None:
    metrics.show_rules_version("v7")
    client = await client_for({"database": up}, False, metrics)
    try:
        live = await client.get("/health/live")
        exposition = await (await client.get("/metrics")).text()
    finally:
        await client.close()

    assert live.status == 503
    assert 'b2_rules_version_info{version="v7"} 1.0' in exposition

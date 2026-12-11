"""Health and metrics endpoints. Liveness only says the process should keep running; readiness
says whether it can do its work right now."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

from aiohttp import web
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest

LOG = logging.getLogger(__name__)

Check = Callable[[], Awaitable[bool]]
_CHECK_TIMEOUT_S = 3.0


async def _run_check(check: Check) -> bool:
    try:
        return await asyncio.wait_for(check(), _CHECK_TIMEOUT_S)
    except TimeoutError:
        return False


def build_app(
    service: str,
    version: str,
    live: Callable[[], bool],
    ready_checks: Mapping[str, Check],
    registry: CollectorRegistry,
) -> web.Application:
    async def liveness(_: web.Request) -> web.Response:
        alive = live()
        return web.json_response(
            {"service": service, "version": version, "status": "UP" if alive else "DOWN"},
            status=200 if alive else 503,
        )

    async def readiness(_: web.Request) -> web.Response:
        names = list(ready_checks)
        results = await asyncio.gather(*(_run_check(ready_checks[name]) for name in names))
        checks = {name: "UP" if ok else "DOWN" for name, ok in zip(names, results, strict=True)}
        ready = all(results)
        return web.json_response(
            {"service": service, "version": version, "status": "UP" if ready else "DOWN", "checks": checks},
            status=200 if ready else 503,
        )

    async def metrics(_: web.Request) -> web.Response:
        return web.Response(body=generate_latest(registry), headers={"Content-Type": CONTENT_TYPE_LATEST})

    app = web.Application()
    app.router.add_get("/health/live", liveness)
    app.router.add_get("/health/ready", readiness)
    app.router.add_get("/metrics", metrics)
    return app


async def start(app: web.Application, port: int) -> web.AppRunner:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()  # noqa: S104 - the container's only interface
    LOG.info("health and metrics on :%d", port)
    return runner

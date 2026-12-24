"""Builds the relay and the worker from the settings and runs them until SIGTERM."""

from __future__ import annotations

import asyncio
import logging
import signal
from datetime import UTC, datetime
from importlib.metadata import version

import httpx

from b2side import http_server
from b2side.broker import RabbitBroker
from b2side.cbs_client import CbsClient, default_timeout
from b2side.consul_rules import ConsulRules
from b2side.consumer import Consumer
from b2side.metrics import Metrics
from b2side.oracle_store import OracleStore
from b2side.relay import Relay
from b2side.settings import Settings
from b2side.statements import StatementWriter
from b2side.worker import Worker

LOG = logging.getLogger(__name__)

VERSION = version("b2side")
#: A broker connection gone this long makes liveness fail, so the container restarts and tries
#: the next RabbitMQ node instead of waiting forever for one that is down.
BROKER_GRACE_S = 60.0


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _stop_on_signals() -> asyncio.Event:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    return stop


def _open_store(settings: Settings) -> OracleStore:
    return OracleStore.open(
        dsn=settings.db_dsn,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        schema=settings.db_schema,
        pool_max=settings.db_pool_max,
    )


async def run_relay(settings: Settings) -> None:
    stop = _stop_on_signals()
    metrics = Metrics.create()
    store = _open_store(settings)
    broker = await RabbitBroker.connect(settings.amqp_url_list(), settings.amqp_exchange, settings.prefetch)
    runner = await http_server.start(
        http_server.build_app(
            "b2-relay",
            VERSION,
            live=lambda: broker.disconnected_for_s() < BROKER_GRACE_S,
            ready_checks={"database": store.ping, "broker": _as_check(broker.is_connected)},
            registry=metrics.registry,
        ),
        settings.http_port,
    )
    try:
        relay = Relay(store, broker, settings.environment, settings.relay_batch_size, metrics)
        await relay.run(settings.relay_interval_s, settings.relay_reopen_after_s, stop)
    finally:
        await runner.cleanup()
        await broker.close()
        await store.close()


async def run_worker(settings: Settings) -> None:
    stop = _stop_on_signals()
    metrics = Metrics.create()
    store = _open_store(settings)
    async with (
        httpx.AsyncClient(
            base_url=str(settings.consul_url), timeout=httpx.Timeout(10.0, connect=3.0)
        ) as consul_http,
        httpx.AsyncClient(
            base_url=str(settings.cbs_url), timeout=default_timeout(settings.cbs_timeout_s)
        ) as cbs_http,
    ):
        rules = ConsulRules(
            consul_http, settings.rules_key, settings.consul_token.get_secret_value(), metrics
        )
        await rules.load()
        broker = await RabbitBroker.connect(
            settings.amqp_url_list(), settings.amqp_exchange, settings.prefetch
        )
        core_banking = CbsClient(cbs_http, settings.environment)
        worker = Worker(store, rules, core_banking, _utc_now, metrics)
        statements = StatementWriter(store, core_banking, _utc_now, metrics)
        runner = await http_server.start(
            http_server.build_app(
                "b2-worker",
                VERSION,
                live=lambda: broker.disconnected_for_s() < BROKER_GRACE_S,
                ready_checks={
                    "database": store.ping,
                    "broker": _as_check(broker.is_connected),
                    "rules": _as_check(rules.is_loaded),
                },
                registry=metrics.registry,
            ),
            settings.http_port,
        )
        try:
            cancel_submitted = await broker.consume(
                settings.queue_submitted,
                Consumer(settings.queue_submitted, worker.on_submitted, settings.environment, metrics, stop),
            )
            cancel_accepted = await broker.consume(
                settings.queue_accepted,
                Consumer(settings.queue_accepted, worker.on_accepted, settings.environment, metrics, stop),
            )
            LOG.info("worker %s started for %s", VERSION, settings.environment)
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(rules.watch(stop))
                tasks.create_task(statements.run(settings.statements_every_s, stop))
            await cancel_submitted()
            await cancel_accepted()
        finally:
            await runner.cleanup()
            await broker.close()
            await store.close()
    LOG.info("worker stopped")


def _as_check(predicate: object) -> http_server.Check:
    if not callable(predicate):
        raise TypeError("a readiness check must be callable")

    async def check() -> bool:
        return bool(predicate())

    return check

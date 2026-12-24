from __future__ import annotations

import ssl
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from borelease.environments import Environments

from bodrill.broker import Broker
from bodrill.clients import Client
from bodrill.desktop import Desktop
from bodrill.incidents import Access
from bodrill.lab import Environment, Payee
from bodrill.releases import Releases

from .fakes import Bank, FakeBoRelease, FakeDatabase, FakeEdge, FakeHistory, release


@pytest.fixture
def kyiv(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The clock on the wall of the desktop, two hours ahead of UTC in winter."""
    monkeypatch.setenv("TZ", "Europe/Kyiv")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def environment() -> Environment:
    return Environment(
        name="test",
        pdb="BOTEST",
        web="https://bo-test.localhost:9443",
        backoffice="https://backoffice-test.localhost:9443",
        edge="test01",
        rabbit_node="rabbit-test",
        host_group="bankops/test",
        client_code="40000001",
        client_name="ТОВ «Лаб Зерно»",
        payer_iban="UA593999990000000002600100001",
        payee=Payee("UA963888880000000002600900001", "ПрАТ «Постачальник & Агро»", "12345678"),
        blocked_payee=Payee("UA693888880000000002600900002", "ФОП Коваленко Іван", "3012345678"),
    )


@pytest.fixture
def bank() -> Bank:
    return Bank()


@pytest.fixture
def state(tmp_path: Path) -> Path:
    """The lab's directory, in which both environments run release 0.2.0."""
    package = release(tmp_path / "releases/packages", "0.2.0")
    for name in ("test", "prod"):
        Environments(tmp_path / "releases").point(name, package)
    return tmp_path


@pytest.fixture
def bo_release(state: Path, bank: Bank) -> FakeBoRelease:
    return FakeBoRelease(state, bank)


@pytest.fixture
def access(environment: Environment, bank: Bank, state: Path, bo_release: FakeBoRelease) -> Access:
    (state / "drills").mkdir()
    desktop = Desktop(bank.run)
    return Access(
        environment=environment,
        client=Client(
            environment, "token", ssl.create_default_context(), httpx.MockTransport(bank.web), lambda _: None
        ),
        database=FakeDatabase(bank),
        broker=Broker(lambda arguments: desktop.in_container("rabbit-test", ["rabbitmqctl", *arguments])),
        edge=FakeEdge(environment, state, bank),
        desktop=desktop,
        releases=Releases(state, state, bo_release),
        history=FakeHistory(bank),
        directory=state / "drills",
    )

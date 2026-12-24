"""Against a real node, whose rabbitmqctl is asked in its container, as in the lab."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from bodrill.broker import Broker
from bodrill.desktop import run
from bodrill.incidents import DiskAlarm

from .conftest import required_env


@pytest.fixture
def broker() -> Iterator[Broker]:
    container = required_env("TEST_RABBITMQ_CONTAINER")
    opened = Broker(lambda arguments: run(["docker", "exec", container, "rabbitmqctl", *arguments]))
    before = opened.disk_limit()
    yield opened
    opened.set_disk_limit(before)


def test_a_limit_above_the_free_space_is_an_alarm_until_it_is_lowered(broker: Broker) -> None:
    before = broker.disk_limit()
    assert broker.takes_messages()

    broker.set_disk_limit(DiskAlarm.LIMIT)
    assert not broker.takes_messages()
    assert broker.disk_limit() == DiskAlarm.LIMIT

    broker.set_disk_limit(before)
    assert broker.takes_messages()
    assert broker.disk_limit() == before

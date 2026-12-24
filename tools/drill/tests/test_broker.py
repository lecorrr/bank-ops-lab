from __future__ import annotations

from collections.abc import Sequence

from bodrill.broker import Broker

#: What rabbitmqctl of 4.4.1 prints, without the parts that a drill does not read.
QUIET = '{"alarms":[],"disk_free":41322631168,"disk_free_limit":1000000000,"rabbitmq_version":"4.4.1"}'
ALARM = (
    '{"alarms":[{"node":"rabbit@rabbit-test","type":"resource_limit","resource":"disk"}],'
    '"disk_free":41322618880,"disk_free_limit":10000000000000,"rabbitmq_version":"4.4.1"}'
)


def test_a_broker_with_an_alarm_takes_no_messages() -> None:
    assert Broker(lambda _: QUIET).takes_messages()
    assert not Broker(lambda _: ALARM).takes_messages()


def test_the_limit_is_read_and_set_in_bytes() -> None:
    seen: list[list[str]] = []

    def control(arguments: Sequence[str]) -> str:
        seen.append(list(arguments))
        return QUIET

    broker = Broker(control)
    broker.set_disk_limit(broker.disk_limit() * 2)
    assert seen == [
        ["--quiet", "status", "--formatter", "json"],
        ["set_disk_free_limit", "2000000000"],
    ]

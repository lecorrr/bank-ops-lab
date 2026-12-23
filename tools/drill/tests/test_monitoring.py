"""The answers have the form that Zabbix 7.0.32 gives them."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from bodrill.errors import DrillError
from bodrill.monitoring import Alert, Monitoring

SINCE = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
UNTIL = datetime(2026, 12, 24, 13, 0, tzinfo=UTC)
EVENT = {
    "eventid": "812",
    "clock": str(int(SINCE.timestamp()) + 300),
    "name": "bo-web does not answer through the edge (status 503)",
    "severity": "4",
    "hosts": [{"hostid": "10640", "name": "edge01"}],
}


class Zabbix:
    def __init__(self, **answers: Any) -> None:
        self.answers = {
            "user.login": "a-session",
            "hostgroup.get": [{"groupid": "22"}],
            "event.get": [EVENT],
            "user.logout": True,
        } | answers
        self.calls: list[tuple[str, Any, str | None]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append((body["method"], body["params"], request.headers.get("Authorization")))
        answer = self.answers[body["method"]]
        key = "error" if isinstance(answer, dict) and "code" in answer else "result"
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], key: answer})

    def alerts(self) -> list[Alert]:
        reader = Monitoring("http://zabbix/api_jsonrpc.php", "grafana", "pw", httpx.MockTransport(self))
        return reader.alerts("bankops/prod", SINCE, UNTIL)


def test_the_alerts_of_a_group_and_a_time() -> None:
    zabbix = Zabbix()

    assert zabbix.alerts() == [
        Alert(datetime(2026, 12, 24, 12, 5, tzinfo=UTC), "High", EVENT["name"], "edge01")  # type: ignore[arg-type]
    ]
    methods = [method for method, _, _ in zabbix.calls]
    assert methods == ["user.login", "hostgroup.get", "event.get", "user.logout"]
    (_, asked, session) = zabbix.calls[2]
    assert session == "Bearer a-session"
    assert (asked["groupids"], asked["severities"], asked["value"]) == (["22"], [2, 3, 4, 5], [1])
    assert asked["time_till"] - asked["time_from"] == 3600


def test_the_session_is_closed_whatever_happens() -> None:
    zabbix = Zabbix(**{"hostgroup.get": []})

    with pytest.raises(DrillError, match="no host group bankops/prod, or grafana may not read it"):
        zabbix.alerts()
    assert zabbix.calls[-1][0] == "user.logout"


def test_a_refusal_is_passed_on() -> None:
    refusal = {"code": -32500, "message": "Application error.", "data": "Incorrect user name or password."}

    with pytest.raises(DrillError, match=r"refuses user\.login: Application error\. Incorrect user name"):
        Zabbix(**{"user.login": refusal}).alerts()


def test_a_zabbix_that_is_off_is_told() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    reader = Monitoring("http://zabbix/api", "grafana", "pw", httpx.MockTransport(refuse))
    with pytest.raises(DrillError, match=r"Zabbix does not answer user\.login: Connection refused"):
        reader.alerts("bankops/prod", SINCE, UNTIL)

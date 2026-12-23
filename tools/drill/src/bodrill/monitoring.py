"""What Zabbix has noticed. A drill reads it for the timeline of the postmortem, when the incident is over:
to look there while it lasts is up to whoever works on it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from bodrill.errors import DrillError

#: What goes to the on-call group: Warning and worse (roles/zabbix_config).
_SEVERITIES = {"2": "Warning", "3": "Average", "4": "High", "5": "Disaster"}
_PROBLEM = 1


@dataclass(frozen=True)
class Alert:
    at: datetime
    severity: str
    name: str
    host: str


class Monitoring:
    """Reads as the user that Grafana has in Zabbix, who sees the lab's hosts and changes nothing."""

    def __init__(
        self, api: str, user: str, password: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._api = api
        self._user = user
        self._password = password
        self._transport = transport

    def alerts(self, host_group: str, since: datetime, until: datetime) -> list[Alert]:
        """The problems that began on the hosts of a group in this time, the first one first."""
        with httpx.Client(timeout=15, transport=self._transport, trust_env=False) as http:
            session = self._call(
                http, None, "user.login", {"username": self._user, "password": self._password}
            )
            try:
                return self._alerts(http, session, host_group, since, until)
            finally:
                self._call(http, session, "user.logout", [])

    def _alerts(
        self, http: httpx.Client, session: str, host_group: str, since: datetime, until: datetime
    ) -> list[Alert]:
        groups = self._call(http, session, "hostgroup.get", {"filter": {"name": [host_group]}})
        if not groups:
            raise DrillError(f"Zabbix has no host group {host_group}, or {self._user} may not read it")
        events = self._call(
            http,
            session,
            "event.get",
            {
                "output": ["clock", "name", "severity"],
                "selectHosts": ["name"],
                "groupids": [groups[0]["groupid"]],
                "value": [_PROBLEM],
                "severities": [int(severity) for severity in _SEVERITIES],
                "time_from": int(since.timestamp()),
                "time_till": int(until.timestamp()),
                "sortfield": ["clock", "eventid"],
                "sortorder": "ASC",
            },
        )
        return [
            Alert(
                at=datetime.fromtimestamp(int(event["clock"]), tz=UTC),
                severity=_SEVERITIES[event["severity"]],
                name=event["name"],
                host=", ".join(host["name"] for host in event["hosts"]),
            )
            for event in events
        ]

    def _call(self, http: httpx.Client, session: str | None, method: str, parameters: Any) -> Any:
        headers = {"Authorization": f"Bearer {session}"} if session else {}
        request = {"jsonrpc": "2.0", "method": method, "params": parameters, "id": 1}
        try:
            answer = http.post(self._api, json=request, headers=headers)
            answer.raise_for_status()
            content = answer.json()
        except (httpx.HTTPError, ValueError) as e:
            raise DrillError(f"Zabbix does not answer {method}: {e}") from e
        if "error" in content:
            error = content["error"]
            raise DrillError(f"Zabbix refuses {method}: {error['message']} {error.get('data', '')}".strip())
        return content["result"]

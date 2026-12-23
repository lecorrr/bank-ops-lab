"""What a drill does in RabbitMQ, through the management API that each environment has on the desktop's
loopback."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from bodrill.errors import DrillError

DOCUMENTS = "bo.documents"
DEAD_LETTERS = "b2.dead-letter"


class Broker:
    def __init__(
        self, api: str, vhost: str, user: str, password: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._api = f"{api}/api"
        self._login = (user, password)
        self._vhost = quote(vhost, safe="")
        self._transport = transport

    def publish(self, routing_key: str, body: str, message_id: str) -> None:
        """Puts a message where the relay puts its own, with the same properties."""
        answer = self._ask(
            "POST",
            f"/exchanges/{self._vhost}/{DOCUMENTS}/publish",
            {
                "routing_key": routing_key,
                "payload": body,
                "payload_encoding": "string",
                "properties": {
                    "delivery_mode": 2,
                    "content_type": "application/json",
                    "message_id": message_id,
                },
            },
        )
        if not answer.json()["routed"]:
            raise DrillError(f"RabbitMQ has no queue for {routing_key}")

    def waiting(self, queue: str) -> int:
        """How many messages a queue holds. RabbitMQ counts them every five seconds."""
        return int(self._ask("GET", f"/queues/{self._vhost}/{queue}").json().get("messages", 0))

    def purge(self, queue: str) -> None:
        self._ask("DELETE", f"/queues/{self._vhost}/{queue}/contents")

    def _ask(self, method: str, path: str, body: object = None) -> httpx.Response:
        try:
            with httpx.Client(
                base_url=self._api,
                auth=self._login,
                timeout=15,
                transport=self._transport,
                trust_env=False,
            ) as http:
                answer = http.request(method, path, json=body)
            answer.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise DrillError(f"RabbitMQ answers {e.response.status_code} to {method} {path}") from e
        except httpx.TransportError as e:
            raise DrillError(f"RabbitMQ does not answer: {e}") from e
        return answer

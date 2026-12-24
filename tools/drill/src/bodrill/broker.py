"""What a drill does to RabbitMQ, with rabbitmqctl in the container of a node, the way an operator would."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any


class Broker:
    def __init__(self, control: Callable[[Sequence[str]], str]) -> None:
        """control runs rabbitmqctl with these arguments and returns what it prints."""
        self._control = control

    def takes_messages(self) -> bool:
        """Not while it has an alarm: RabbitMQ then reads nothing from a connection that publishes."""
        return not self._status()["alarms"]

    def disk_limit(self) -> int:
        """How many bytes of its disk have to be free. With less, RabbitMQ raises an alarm."""
        return int(self._status()["disk_free_limit"])

    def set_disk_limit(self, limit: int) -> None:
        """Until the node restarts, and then the limit in its configuration counts again."""
        self._control(["set_disk_free_limit", str(limit)])

    def _status(self) -> Any:
        return json.loads(self._control(["--quiet", "status", "--formatter", "json"]))

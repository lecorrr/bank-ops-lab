from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from bobackup.backups import Backups
from bobackup.podman import Done

from .fakes import FakePodman

KYIV = ZoneInfo("Europe/Kyiv")


class Desk:
    """What a command says, and the time and the room that it finds."""

    def __init__(self, state: Path) -> None:
        self.podman = FakePodman()
        self.said: list[str] = []
        self.now = datetime(2026, 12, 24, 21, 0, tzinfo=KYIV)
        self.room = Done(0, "enough")
        self.state = state
        self.backups = Backups(self.podman, state, lambda: self.room, self.said.append, lambda: self.now)


@pytest.fixture
def podman() -> FakePodman:
    return FakePodman()


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    secret = tmp_path / "state/secrets/oracle-sys"
    secret.parent.mkdir(parents=True)
    secret.write_text("a-password\n")
    return Desk(tmp_path / "state")

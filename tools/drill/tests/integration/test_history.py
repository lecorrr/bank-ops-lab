"""The statements of the drill history-gone, on the pipeline's Oracle. That the entries come back from a file
is tested with the backups, whose tools do it."""

from __future__ import annotations

from pathlib import Path

import pytest
from bobackup.podman import Podman

from bodrill.history import History

from .conftest import Dba, podman_is_docker


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> History:
    podman_is_docker(tmp_path, monkeypatch)
    return History(Podman(), "BOTEST")


def test_the_history_is_gone_and_goes_on_with_the_next_payment(history: History, dba: Dba) -> None:
    dba.submit(3)
    before = history.entries()
    assert before.rows >= 3
    assert history.entries(before.last) == before

    history.lose()
    assert history.entries().rows == 0
    dba.submit(2)
    assert history.entries().rows == 2
    assert history.entries(before.last).rows == 0

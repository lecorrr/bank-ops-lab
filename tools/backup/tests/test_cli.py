from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from bobackup.cli import main
from bobackup.podman import Done

from .conftest import Desk


def test_a_command_that_fails_says_why_and_ends_with_an_error(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.podman.running.clear()
    assert main(["run"], desk.backups) == 1
    assert capsys.readouterr().err == "bo-backup: Oracle does not run: make up\n"


def test_the_timers_name_the_age(desk: Desk) -> None:
    assert main(["run", "--older-than", "31"], desk.backups) == 0
    assert desk.said == ["The last backup is 30 h old."]
    assert main(["try", "--older-than", "168"], desk.backups) == 0
    assert main(["list"], desk.backups) == 0


def test_a_copy_of_a_moment_and_its_end(desk: Desk) -> None:
    desk.now = datetime(2026, 12, 24, 21, 0).astimezone()
    assert main(["copy", "2026-12-24 14:02"], desk.backups) == 0
    assert main(["end"], desk.backups) == 0
    assert "The copy is gone." in desk.said
    assert main(["rows", "prod", "documents"], desk.backups) == 1


@pytest.mark.parametrize("moment", ["yesterday", "2026-12-24", "2026-13-01 10:00"])
def test_a_moment_has_a_day_and_a_time(desk: Desk, moment: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["copy", moment], desk.backups)
    assert "is not a time like '2026-12-24 14:02'" in capsys.readouterr().err


def test_nothing_is_replaced_before_somebody_has_typed_it(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert main(["restore"], desk.backups) == 1
    assert desk.podman.asked == []
    assert "replaces the database of prod and test with its backup" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda _: "restore")
    assert main(["restore"], desk.backups) == 0
    assert main(["restore", "--yes"], desk.backups) == 0


def test_an_export_needs_a_directory(desk: Desk, tmp_path: Path) -> None:
    assert main(["export", str(tmp_path / "nowhere")], desk.backups) == 1


def test_ctrl_c_is_no_traceback(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    def interrupted(*_: object) -> Done:
        raise KeyboardInterrupt

    desk.podman._execute = interrupted
    assert main(["run"], desk.backups) == 130
    assert "interrupted" in capsys.readouterr().err

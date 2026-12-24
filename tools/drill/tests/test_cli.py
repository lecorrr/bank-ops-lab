from __future__ import annotations

from pathlib import Path

import pytest
from borelease.errors import PackageError

from bodrill.cli import main
from bodrill.lab import REPO, Lab


def test_the_list_needs_no_lab(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list"], Lab(REPO, tmp_path)) == 0
    assert "uploads-hang" in capsys.readouterr().out


def test_an_error_is_one_line_and_an_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check"], Lab(REPO, tmp_path)) == 1
    assert capsys.readouterr().err == "bo-drill: no drill is open; make drill starts one\n"


def test_without_the_labs_secrets_there_is_no_drill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["start", "payments-wait"], Lab(REPO, tmp_path)) == 1
    assert "test-client-40000001 is missing; make lab creates it" in capsys.readouterr().err


def test_a_damaged_package_is_no_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def damaged(*_: object) -> None:
        raise PackageError("bo-0.2.0 is damaged: release.json is missing")

    monkeypatch.setattr("bodrill.drills.Drills.show", damaged)
    assert main(["list"], Lab(REPO, tmp_path)) == 1
    assert capsys.readouterr().err == "bo-drill: bo-0.2.0 is damaged: release.json is missing\n"


def test_ctrl_c_is_no_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("bodrill.drills.Drills.show", interrupted)
    assert main(["list"], Lab(REPO, tmp_path)) == 130
    assert capsys.readouterr().err == "bo-drill: interrupted\n"

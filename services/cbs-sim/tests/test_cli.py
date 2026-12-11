from __future__ import annotations

import pytest

from cbssim import cli


def test_serve_refuses_to_start_without_configuration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("CBS_ENVIRONMENT", "CBS_DATABASE", "CBS_ACCOUNTS_FILE", "CBS_ADMIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CBS_ADMIN_TOKEN", "short")

    assert cli.main(["serve"]) == 2
    error = capsys.readouterr().err
    assert "CBS_ENVIRONMENT: Field required" in error
    assert "CBS_ADMIN_TOKEN: Value should have at least 20 items" in error


def test_healthcheck_fails_when_nothing_listens() -> None:
    assert cli.main(["healthcheck", "--port", "9"]) == 1

from __future__ import annotations

from pathlib import Path

import pytest

from bodrill.desktop import Desktop, log_to, run
from bodrill.errors import DrillError


def test_what_a_command_prints_is_returned() -> None:
    assert run(["cat"], b"text") == "text"


def test_a_command_that_fails_says_why() -> None:
    with pytest.raises(DrillError, match=r"^sh -c echo no such host >&2; exit 3: no such host$"):
        run(["sh", "-c", "echo no such host >&2; exit 3"])
    with pytest.raises(DrillError, match=r"^false: exit 1$"):
        run(["false"])


def test_a_long_command_prints_into_its_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = tmp_path / "log"
    monkeypatch.setenv("VIRTUAL_ENV", "/somewhere/.venv")

    assert log_to(["sh", "-c", "pwd; echo wrong$VIRTUAL_ENV >&2; exit 2"], tmp_path, log) == 2
    assert log.read_text(encoding="utf-8") == f"{tmp_path}\nwrong\n"
    log_to(["echo", "again"], tmp_path, log)
    assert log.read_text(encoding="utf-8").endswith("wrong\nagain\n")


def test_a_unit_runs_when_systemd_says_active() -> None:
    answers = iter(["active\n", "inactive\n", "failed\n"])

    assert [Desktop(lambda *_: next(answers)).runs("x.timer") for _ in range(3)] == [True, False, False]


def test_a_container_is_reached_through_podman() -> None:
    seen: list[tuple[list[str], bytes | None]] = []

    def note(argv: object, stdin: bytes | None) -> str:
        assert isinstance(argv, list)
        seen.append((argv, stdin))
        return ""

    Desktop(note).in_container("edge01", ["nginx", "-t"])
    Desktop(note).in_container("edge01", ["tee", "/etc/x"], b"content")
    assert seen == [
        (["podman", "exec", "edge01", "nginx", "-t"], None),
        (["podman", "exec", "--interactive", "edge01", "tee", "/etc/x"], b"content"),
    ]

"""The commands with which a drill reaches into the lab from the desktop: systemd for its units here, and
podman for what is inside a container, which the lab hosts are as well."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from bodrill.errors import DrillError

Run = Callable[[Sequence[str], bytes | None], str]


def run(argv: Sequence[str], stdin: bytes | None = None) -> str:
    """Runs a command and returns what it printed. Its error output becomes the error's text."""
    done = subprocess.run(argv, input=stdin, capture_output=True, check=False)
    if done.returncode != 0:
        detail = done.stderr.decode(errors="replace").strip() or f"exit {done.returncode}"
        raise DrillError(f"{' '.join(argv)}: {detail}")
    return done.stdout.decode(errors="replace")


def log_to(argv: Sequence[str], directory: Path, log: Path) -> int:
    """Runs a long command with all its output in a file, and returns its exit code."""
    # uv would warn that this tool's environment is not the other tool's.
    environment = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
    with log.open("ab") as file:
        return subprocess.run(
            argv,
            cwd=directory,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=file,
            stderr=file,
            check=False,
        ).returncode


class Desktop:
    def __init__(self, run: Run = run) -> None:
        self._run = run

    def stop(self, unit: str) -> None:
        self._run(["systemctl", "--user", "stop", unit], None)

    def start(self, unit: str) -> None:
        self._run(["systemctl", "--user", "start", unit], None)

    def runs(self, unit: str) -> bool:
        state = self._run(["systemctl", "--user", "show", "--property=ActiveState", "--value", unit], None)
        return state.strip() == "active"

    def in_container(self, container: str, argv: Sequence[str], stdin: bytes | None = None) -> str:
        """Runs a command as root in a container of the lab."""
        interactive = ["--interactive"] if stdin is not None else []
        return self._run(["podman", "exec", *interactive, container, *argv], stdin)

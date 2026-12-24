"""The lab's containers and volumes, through podman's command line."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from bobackup.errors import BackupError


@dataclass(frozen=True)
class Done:
    code: int
    out: str
    err: str = ""


type Execute = Callable[[Sequence[str], str], Done]


def execute(argv: Sequence[str], stdin: str = "") -> Done:
    done = subprocess.run(argv, input=stdin.encode(), capture_output=True, check=False)
    return Done(done.returncode, done.stdout.decode(errors="replace"), done.stderr.decode(errors="replace"))


class Podman:
    def __init__(self, execute: Execute = execute) -> None:
        self._execute = execute

    def call(self, *arguments: str) -> str:
        """Runs podman and returns what it printed."""
        done = self._execute(["podman", *arguments], "")
        if done.code != 0:
            reason = done.err.strip() or done.out.strip() or f"exit {done.code}"
            raise BackupError(f"podman {arguments[0]}: {reason}")
        return done.out

    def exec(
        self, container: str, argv: Sequence[str], stdin: str = "", env: Mapping[str, str] | None = None
    ) -> Done:
        """Runs a command in a container. How it ended is the caller's business."""
        variables = [part for name, value in (env or {}).items() for part in ("--env", f"{name}={value}")]
        return self._execute(["podman", "exec", "-i", *variables, container, *argv], stdin)

    def runs(self, container: str) -> bool:
        done = self._execute(
            ["podman", "container", "inspect", "--format", "{{.State.Running}}", container], ""
        )
        return done.code == 0 and done.out.strip() == "true"

    def image_of(self, container: str) -> str:
        return self.call("container", "inspect", "--format", "{{.Config.Image}}", container).strip()

    def remove(self, container: str, *volumes: str) -> None:
        """Without a complaint about what is not there."""
        self._execute(["podman", "rm", "--force", "--volumes", container], "")
        for volume in volumes:
            self._execute(["podman", "volume", "rm", "--force", volume], "")

    def remove_network(self, name: str) -> None:
        self._execute(["podman", "network", "rm", "--force", name], "")

    def save(self, container: str, argv: Sequence[str], path: Path) -> None:
        """Keeps what a command prints, byte for byte, in a file that only you can read."""
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        unfinished = path.with_name(path.name + ".new")
        unfinished.touch(mode=0o600)
        with unfinished.open("wb") as file:
            done = subprocess.run(
                ["podman", "exec", container, *argv], stdout=file, stderr=subprocess.PIPE, check=False
            )
        if done.returncode != 0:
            unfinished.unlink()
            raise BackupError(f"{argv[0]} in {container}: {done.stderr.decode(errors='replace').strip()}")
        unfinished.replace(path)

    def load(self, container: str, argv: Sequence[str], path: Path) -> None:
        """Gives a command a file to read."""
        with path.open("rb") as file:
            done = subprocess.run(
                ["podman", "exec", "-i", container, *argv], stdin=file, capture_output=True, check=False
            )
        if done.returncode != 0:
            raise BackupError(f"{argv[0]} in {container}: {done.stderr.decode(errors='replace').strip()}")

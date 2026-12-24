"""How the trial restores went, which prove the backups: one file for each."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from bobackup.errors import BackupError


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    began_at: AwareDatetime
    ended_at: AwareDatetime
    #: From an empty container to an open database.
    seconds: int | None = None
    #: The rows of Business Online that were there again, for each pluggable database.
    rows: dict[str, int] = {}
    problem: str | None = None


class Trials:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def all(self) -> list[Trial]:
        """The oldest first."""
        found = []
        for path in sorted(self._directory.glob("*.json")):
            try:
                found.append(Trial.model_validate_json(path.read_bytes()))
            except ValidationError as e:
                raise BackupError(f"{path} is not the record of a trial restore") from e
        return found

    def last_good(self) -> Trial | None:
        return next((trial for trial in reversed(self.all()) if trial.problem is None), None)

    def add(self, trial: Trial) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._directory / f"{trial.began_at:%Y%m%d-%H%M%S}.json"
        unfinished = path.with_suffix(".new")
        with unfinished.open("w", encoding="utf-8") as file:
            file.write(trial.model_dump_json(indent=2) + "\n")
            file.flush()
            os.fsync(file.fileno())
        unfinished.replace(path)

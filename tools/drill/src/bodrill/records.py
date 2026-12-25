"""One file per drill, 0001.json, with what the drill has changed: whatever happens to the desktop in the
middle of one, the next command knows what there is to put back."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, MutableMapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from bodrill.errors import DrillError

State = Literal["starting", "open", "resolved", "given up", "broke off"]


def _now() -> datetime:
    return datetime.now(tz=UTC).replace(microsecond=0)


class Drill(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: Annotated[int, Field(ge=1)]
    incident: str
    environment: Literal["test", "prod"]
    #: What the environment ran when it began.
    release: str
    state: State = "starting"
    began_at: AwareDatetime
    reported_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    facts: dict[str, str] = Field(default_factory=dict)

    @property
    def ticket(self) -> str:
        return f"INC-{self.number:04}"

    @property
    def reported(self) -> datetime:
        """When there was a ticket. A drill whose start broke off had none, and counts from its beginning."""
        return self.reported_at or self.began_at

    @property
    def over(self) -> datetime:
        """When it was over. Only a drill that is has such a time."""
        if self.ended_at is None:
            raise ValueError(f"{self.ticket} is not over")
        return self.ended_at

    @property
    def is_over(self) -> bool:
        return self.state not in {"starting", "open"}


class Records:
    def __init__(
        self,
        directory: Path,
        now: Callable[[], datetime] = _now,
        written_up: Callable[[], int] = lambda: 0,
    ) -> None:
        """written_up is the highest number that a postmortem has. Those are in git, and outlive the lab and
        the records in it."""
        self.directory = directory
        self.now = now
        self._written_up = written_up

    def all(self) -> list[Drill]:
        """Every drill, the oldest first."""
        found = []
        for path in self.directory.glob("*.json"):
            try:
                found.append(Drill.model_validate_json(path.read_bytes()))
            except ValidationError as e:
                raise DrillError(f"{path} is not a drill's record") from e
        return sorted(found, key=lambda drill: drill.number)

    def current(self) -> Drill | None:
        """The drill that is not over, of which there is one at most."""
        return next((drill for drill in self.all() if not drill.is_over), None)

    def start(self, incident: str, environment: str, release: str) -> Drill:
        drill = Drill.model_validate(
            {
                "number": max([self._written_up(), *(drill.number for drill in self.all())]) + 1,
                "incident": incident,
                "environment": environment,
                "release": release,
                "began_at": self.now(),
            }
        )
        self.save(drill)
        return drill

    def report(self, drill: Drill) -> None:
        drill.state, drill.reported_at = "open", self.now()
        self.save(drill)

    def end(self, drill: Drill, state: State) -> None:
        drill.state, drill.ended_at = state, self.now()
        self.save(drill)

    def save(self, drill: Drill) -> None:
        """Writes the record to the disk, not only to the page cache: a power cut may be next."""
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{drill.number:04}.json"
        new = path.with_suffix(".new")
        with new.open("w", encoding="utf-8") as file:
            file.write(drill.model_dump_json(indent=2) + "\n")
            file.flush()
            os.fsync(file.fileno())
        new.replace(path)
        # The new name is a change of the directory, which has to reach the disk as well.
        directory = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


class SavedFacts(MutableMapping[str, str]):
    """The facts of a drill, each on the disk as soon as it is known."""

    def __init__(self, records: Records, drill: Drill) -> None:
        self._records = records
        self._drill = drill

    def __getitem__(self, key: str) -> str:
        return self._drill.facts[key]

    def __setitem__(self, key: str, value: str) -> None:
        self._drill.facts[key] = value
        self._records.save(self._drill)

    def __delitem__(self, key: str) -> None:
        del self._drill.facts[key]
        self._records.save(self._drill)

    def __iter__(self) -> Iterator[str]:
        return iter(self._drill.facts)

    def __len__(self) -> int:
        return len(self._drill.facts)

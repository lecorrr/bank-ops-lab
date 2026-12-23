"""What each environment runs, and how it got there:

    releases/test -> packages/bo-0.2.0        the release that Ansible installs in test
    releases/deployments/0007-test-0.2.0.json   one record per deployment, in their order
    releases/deployments/0007-test-0.2.0.log    what its steps printed

The link says what should run. The records say what was tried, by which build of a version, and how it
ended; prod takes a release only when they show that it passed on test.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from borelease import manifest
from borelease.errors import ReleaseError
from borelease.manifest import Sha256
from borelease.store import Package

ENVIRONMENTS = ("test", "prod")

#: 0.2.0, or 0.2.1-local.3f9a1c2b for a package that was built here.
Name = Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+(-local\.[0-9a-f]{8})?$")]


class Deployment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    number: Annotated[int, Field(ge=1)]
    environment: Literal["test", "prod"]
    action: Literal["deploy", "rollback"]
    release: Name
    #: The package's fingerprint, in case a version is ever built twice.
    package: Sha256
    replaces: Name
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    result: Literal["running", "passed", "failed"] = "running"
    problem: str | None = None

    @property
    def name(self) -> str:
        return f"{self.number:04}-{self.environment}-{self.release}"


def _now() -> datetime:
    return datetime.now(tz=UTC).replace(microsecond=0)


class Environments:
    def __init__(self, root: Path, now: Callable[[], datetime] = _now) -> None:
        self._root = root
        self._deployments = root / "deployments"
        self._now = now

    def current(self, environment: str) -> Package | None:
        """The release that this environment should run, or None before its first one."""
        link = self._root / environment
        if not link.is_symlink():
            return None
        directory = link.resolve()
        return Package(directory, manifest.read(directory))

    def point(self, environment: str, package: Package) -> None:
        """Names the release that Ansible installs in this environment from now on."""
        link = self._root / environment
        new = link.with_name(f".{environment}.new")
        new.unlink(missing_ok=True)
        new.symlink_to(os.path.relpath(package.directory, self._root), target_is_directory=True)
        new.replace(link)

    def deployments(self, environment: str | None = None) -> list[Deployment]:
        """Every deployment, the oldest first."""
        found = []
        for path in self._deployments.glob("*.json"):
            try:
                deployment = Deployment.model_validate_json(path.read_bytes())
            except ValidationError as e:
                raise ReleaseError(f"{path} is not a deployment's record") from e
            if environment in (None, deployment.environment):
                found.append(deployment)
        return sorted(found, key=lambda deployment: deployment.number)

    def start(
        self, action: Literal["deploy", "rollback"], environment: str, package: Package, replaces: Package
    ) -> Deployment:
        deployment = Deployment.model_validate(
            {
                "number": max((d.number for d in self.deployments()), default=0) + 1,
                "environment": environment,
                "action": action,
                "release": package.name,
                "package": package.fingerprint,
                "replaces": replaces.name,
                "started_at": self._now(),
            }
        )
        self._write(deployment)
        return deployment

    def finish(self, deployment: Deployment, problem: str | None = None) -> Deployment:
        """Records how a deployment ended: passed, unless there was a problem."""
        done = deployment.model_copy(
            update={
                "finished_at": self._now(),
                "result": "failed" if problem else "passed",
                "problem": problem,
            }
        )
        self._write(done)
        return done

    def log(self, deployment: Deployment) -> Path:
        return self._deployments / f"{deployment.name}.log"

    def _write(self, deployment: Deployment) -> None:
        self._deployments.mkdir(parents=True, exist_ok=True)
        path = self._deployments / f"{deployment.name}.json"
        new = path.with_suffix(".new")
        new.write_text(deployment.model_dump_json(indent=2) + "\n", encoding="utf-8")
        new.replace(path)

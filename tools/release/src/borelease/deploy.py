"""Puts a release into an environment and takes it out again.

A deployment points the environment at the package and lets Ansible install what differs: the
migrations, the B2 services, bo-web one node at a time, the back office. Then a payment goes through
the environment end to end. When a step fails, the release before comes back the same way, without
touching the database: a migration only ever adds to the schema, so the older applications work with it.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from borelease.environments import Deployment, Environments
from borelease.errors import ReleaseError
from borelease.manifest import version_key
from borelease.store import Package, Store

#: Runs a command in a directory; its output goes to the terminal and to the end of the log.
Execute = Callable[[list[str], Path, Path], int]
#: Hears about every deployment that has ended, whichever way.
Ended = Callable[[Deployment], None]


class StepError(ReleaseError):
    """A step of a deployment failed; the message names it."""


def execute(argv: list[str], directory: Path, log: Path) -> int:
    # uv sets it for what it starts, this program included, and the uv of the next command warns about it.
    environment = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
    with log.open("a", encoding="utf-8") as file:
        file.write(f"$ {' '.join(argv)}\n")
        file.flush()
        with subprocess.Popen(
            argv,
            cwd=directory,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        ) as process:
            for line in process.stdout or ():
                sys.stdout.write(line)
                sys.stdout.flush()
                file.write(line)
    return process.returncode


class Lab:
    """The steps, each a command of the repository."""

    def __init__(self, repo: Path, run: Execute = execute) -> None:
        self._repo = repo
        self._run = run

    def require_ready(self, environment: str) -> None:
        """Before anything changes, so this leaves no log."""
        command = self._smoke(environment, "--ready")
        self._step(f"{environment} does not answer", command, self._repo, Path(os.devnull))

    def install(self, environment: str, log: Path, migrate: bool) -> None:
        playbook = ["uv", "run", "--locked", "ansible-playbook", "playbooks/apps.yml"]
        variables = json.dumps({"bo_only_env": environment, "bo_schema_migrate": migrate})
        self._step("Ansible failed", [*playbook, "-e", variables], self._repo / "infra/ansible", log)

    def require_payment(self, environment: str, version: str, log: Path) -> None:
        command = self._smoke(environment, "--release", version)
        self._step("the payment through it failed", command, self._repo, log)

    def _smoke(self, environment: str, *options: str) -> list[str]:
        return ["uv", "run", "tools/smoke.py", "--env", environment, *options]

    def _step(self, problem: str, argv: list[str], directory: Path, log: Path) -> None:
        code = self._run(argv, directory, log)
        if code != 0:
            raise StepError(f"{problem} (exit {code})")


class Deployer:
    def __init__(
        self, root: Path, store: Store, environments: Environments, lab: Lab, ended: Ended = lambda _: None
    ) -> None:
        self._root = root
        self._store = store
        self._environments = environments
        self._lab = lab
        self._ended = ended

    def deploy(self, environment: str, package: Package) -> Deployment:
        """Installs a newer release. When it does not pass, the one before comes back and this raises."""
        with self._alone():
            before = self._release_before(environment, package)
            if environment == "prod":
                self._require_passed_on_test(package)
            # After one that did not end well the environment may be down, and this is the way out.
            if self._ended_well(environment):
                self._lab.require_ready(environment)
            started = self._environments.start("deploy", environment, package, before)
            log = self._environments.log(started)
            try:
                self._install(environment, package, log, migrate=True)
            except KeyboardInterrupt as e:
                self._finish(started, "interrupted")
                raise ReleaseError(
                    f"interrupted: {environment} may run parts of both releases. Repeat the deployment, "
                    f"or make rollback ENV={environment}"
                ) from e
            except StepError as e:
                self._finish(started, str(e))
                failed = f"{package.name} did not pass on {environment}: {e}. The log is {log}"
                try:
                    self._put_back(environment, before, package)
                except ReleaseError as again:
                    raise ReleaseError(f"{failed}\n{again}") from again
                raise ReleaseError(f"{failed}\n{before.name} is back on {environment}") from e
            return self._finish(started)

    def rollback(self, environment: str, to: str | None = None) -> Deployment:
        """Puts the release before the current one back. Right after another rollback that would be one step
        further than the first one meant, so it has to be named."""
        with self._alone():
            current = self._require_current(environment)
            before = self._replaced_by(environment, current)
            if before is None:
                raise ReleaseError(
                    f"{environment} started with {current.name}; there is no release before it"
                )
            last = self._environments.deployments(environment)[-1]
            if to is None and last.action == "rollback":
                raise ReleaseError(
                    f"{environment} went back to {current.name} already, on"
                    f" {last.started_at.astimezone():%Y-%m-%d %H:%M}. One more step back is"
                    f" make rollback ENV={environment} RELEASE={before.name}"
                )
            if to not in (None, before.name):
                raise ReleaseError(
                    f"the release before {current.name} on {environment} is {before.name}, not {to}"
                )
            return self._put_back(environment, before, current)

    def _install(self, environment: str, package: Package, log: Path, migrate: bool) -> None:
        self._environments.point(environment, package)
        self._lab.install(environment, log, migrate)
        self._lab.require_payment(environment, package.manifest.version, log)

    def _put_back(self, environment: str, package: Package, current: Package) -> Deployment:
        started = self._environments.start("rollback", environment, package, current)
        log = self._environments.log(started)
        try:
            self._install(environment, package, log, migrate=False)
        except (StepError, KeyboardInterrupt) as e:
            problem = str(e) or "interrupted"
            self._finish(started, problem)
            raise ReleaseError(
                f"{package.name} did not come back on {environment}: {problem}. The log is {log}\n"
                f"Once the cause is gone, make apps installs it again"
            ) from e
        return self._finish(started)

    def _release_before(self, environment: str, package: Package) -> Package:
        """The release that this one replaces, which is also the one that comes back when it fails."""
        current = self._require_current(environment)
        if version_key(package.manifest.version) < version_key(current.manifest.version):
            raise ReleaseError(
                f"{environment} runs {current.name}, which is newer than {package.name}; "
                f"make rollback ENV={environment} goes back"
            )
        if package.fingerprint != current.fingerprint:
            return current
        # The environment points at it already. When what happened there last did not end well, a part of
        # it may be missing, so it may be deployed again.
        before = self._replaced_by(environment, current)
        if before is None or self._ended_well(environment):
            raise ReleaseError(f"{environment} has {package.name} already; make apps installs it again")
        return before

    def _ended_well(self, environment: str) -> bool:
        """Whether what happened last in this environment passed, if anything happened there yet."""
        history = self._environments.deployments(environment)
        return not history or history[-1].result == "passed"

    def _finish(self, started: Deployment, problem: str | None = None) -> Deployment:
        done = self._environments.finish(started, problem)
        self._ended(done)
        return done

    def _require_current(self, environment: str) -> Package:
        current = self._environments.current(environment)
        if current is None:
            raise ReleaseError(f"{environment} has no release yet; make site installs the first one")
        return current

    def _require_passed_on_test(self, package: Package) -> None:
        """The last thing that happened to this build on test is that it passed there."""
        if not package.published:
            raise ReleaseError(f"{package.name} was built here; prod takes published packages only")
        history = [
            deployment
            for deployment in self._environments.deployments("test")
            if deployment.package == package.fingerprint
            or (deployment.action == "rollback" and deployment.replaces == package.name)
        ]
        if not history:
            found = "was never on test"
        elif history[-1].package != package.fingerprint:
            found = "was taken back from test"
        elif history[-1].result != "passed":
            found = "did not pass on test"
        else:
            return
        raise ReleaseError(
            f"{package.name} {found}; "
            f"prod takes it once make deploy ENV=test RELEASE={package.name} has passed"
        )

    def _replaced_by(self, environment: str, current: Package) -> Package | None:
        """The release whose place the current one took, or None when the environment started with it."""
        for deployment in reversed(self._environments.deployments(environment)):
            if deployment.action == "deploy" and deployment.release == current.name:
                return self._store.open(deployment.replaces)
        return None

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """One deployment at a time: two would point one environment at two releases."""
        self._root.mkdir(parents=True, exist_ok=True)
        with (self._root / "lock").open("w") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise ReleaseError("another deployment is running") from e
            yield

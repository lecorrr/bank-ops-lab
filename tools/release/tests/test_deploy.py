"""Deployments with real packages and records; only the commands that would change the lab are faked."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from borelease import deploy as deploying
from borelease.deploy import Deployer, Lab
from borelease.environments import Deployment, Environments
from borelease.errors import ReleaseError
from borelease.store import Package, Store

from .conftest import Releases


class FakeLab:
    """Runs no command, but notes each one and what the environments pointed at when it ran."""

    def __init__(self, environments: Environments) -> None:
        self._environments = environments
        self.steps: list[str] = []
        self.failing: set[str] = set()
        self.interrupted_at = ""

    def __call__(self, argv: list[str], directory: Path, log: Path) -> int:
        if "ansible-playbook" in argv:
            assert directory.name == "ansible"
            variables = json.loads(argv[argv.index("-e") + 1])
            environment = variables["bo_only_env"]
            kind = "migrate and install" if variables["bo_schema_migrate"] else "install"
        else:
            environment = argv[argv.index("--env") + 1]
            kind = "ready" if "--ready" in argv else f"payment through {argv[argv.index('--release') + 1]}"
        current = self._environments.current(environment)
        assert current is not None
        step = f"{kind} {current.name} on {environment}"
        if kind == "ready":
            step = f"ready {environment}"
            assert str(log) == "/dev/null"
        else:
            log.write_text(f"{step}\n")
        self.steps.append(step)
        if step == self.interrupted_at:
            raise KeyboardInterrupt
        return 2 if step in self.failing else 0


@pytest.fixture
def clock() -> Callable[[], datetime]:
    """A minute passes between any two looks at it."""

    def ticks() -> Iterator[datetime]:
        now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
        while True:
            yield now
            now += timedelta(minutes=1)

    times = ticks()
    return lambda: next(times)


@pytest.fixture
def environments(root: Path, clock: Callable[[], datetime]) -> Environments:
    return Environments(root, clock)


@pytest.fixture
def lab(environments: Environments) -> FakeLab:
    return FakeLab(environments)


@pytest.fixture
def ended() -> list[Deployment]:
    return []


@pytest.fixture
def deployer(
    root: Path, store: Store, environments: Environments, lab: FakeLab, ended: list[Deployment]
) -> Deployer:
    return Deployer(root, store, environments, Lab(Path("/repo"), lab), ended.append)


@pytest.fixture(autouse=True)
def _first_release(store: Store, releases: Releases, environments: Environments) -> None:
    releases.build("0.1.0")
    for environment in ("test", "prod"):
        environments.point(environment, store.fetch("0.1.0"))


@pytest.fixture
def new(store: Store, releases: Releases) -> Package:
    releases.build("0.2.0")
    return store.fetch("0.2.0")


def runs(environments: Environments, environment: str = "test") -> str:
    current = environments.current(environment)
    assert current is not None
    return current.name


def history(environments: Environments) -> list[str]:
    return [
        f"{d.environment} {d.action} {d.replaces} -> {d.release}: {d.problem or d.result}"
        for d in environments.deployments()
    ]


def test_a_release_is_installed_and_has_to_carry_a_payment(
    deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    done = deployer.deploy("test", new)

    assert lab.steps == [
        "ready test",
        "migrate and install 0.2.0 on test",
        "payment through 0.2.0 0.2.0 on test",
    ]
    assert (runs(environments), runs(environments, "prod")) == ("0.2.0", "0.1.0")
    assert history(environments) == ["test deploy 0.1.0 -> 0.2.0: passed"]
    log = environments.log(done)
    assert log.name == "0001-test-0.2.0.log"
    assert log.read_text() == "payment through 0.2.0 0.2.0 on test\n"


@pytest.mark.parametrize(
    ("failing", "problem"),
    [
        ("migrate and install 0.2.0 on test", "Ansible failed (exit 2)"),
        ("payment through 0.2.0 0.2.0 on test", "the payment through it failed (exit 2)"),
    ],
)
def test_when_a_release_does_not_pass_the_one_before_comes_back(
    failing: str, problem: str, deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    lab.failing = {failing}

    with pytest.raises(ReleaseError) as refused:
        deployer.deploy("test", new)

    assert str(refused.value).startswith(f"0.2.0 did not pass on test: {problem}. The log is ")
    assert str(refused.value).endswith("\n0.1.0 is back on test")
    assert lab.steps[-2:] == ["install 0.1.0 on test", "payment through 0.1.0 0.1.0 on test"]
    assert runs(environments) == "0.1.0"
    assert history(environments) == [
        f"test deploy 0.1.0 -> 0.2.0: {problem}",
        "test rollback 0.2.0 -> 0.1.0: passed",
    ]


def test_every_deployment_that_ended_is_told(
    deployer: Deployer, environments: Environments, lab: FakeLab, ended: list[Deployment], new: Package
) -> None:
    lab.failing = {"payment through 0.2.0 0.2.0 on test"}
    with pytest.raises(ReleaseError):
        deployer.deploy("test", new)
    lab.failing.clear()
    deployer.deploy("test", new)

    assert [(d.action, d.result) for d in ended] == [
        ("deploy", "failed"),
        ("rollback", "passed"),
        ("deploy", "passed"),
    ]
    assert ended == environments.deployments()


def test_when_nothing_comes_back_both_reasons_are_given(
    deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    lab.failing = {"migrate and install 0.2.0 on test", "install 0.1.0 on test"}

    with pytest.raises(ReleaseError) as refused:
        deployer.deploy("test", new)

    assert "0.2.0 did not pass on test: Ansible failed" in str(refused.value)
    assert "0.1.0 did not come back on test: Ansible failed" in str(refused.value)
    assert "make apps installs it again" in str(refused.value)
    assert runs(environments) == "0.1.0"

    # And make deploy may try again from there.
    lab.failing.clear()
    deployer.deploy("test", new)
    assert history(environments)[-1] == "test deploy 0.1.0 -> 0.2.0: passed"


def test_nothing_starts_on_an_environment_that_does_not_answer(
    deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    lab.failing = {"ready test"}

    with pytest.raises(ReleaseError, match="test does not answer"):
        deployer.deploy("test", new)

    assert lab.steps == ["ready test"]
    assert (runs(environments), history(environments)) == ("0.1.0", [])


def test_prod_takes_a_release_after_it_passed_on_test(
    deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    with pytest.raises(
        ReleaseError, match=r"0\.2\.0 was never on test; prod takes it once make deploy ENV=test"
    ):
        deployer.deploy("prod", new)

    lab.failing = {"payment through 0.2.0 0.2.0 on test"}
    with pytest.raises(ReleaseError, match="did not pass on test"):
        deployer.deploy("test", new)
    with pytest.raises(ReleaseError, match=r"0\.2\.0 was taken back from test"):
        deployer.deploy("prod", new)

    lab.failing.clear()
    deployer.deploy("test", new)
    deployer.deploy("prod", new)
    assert runs(environments, "prod") == "0.2.0"


def test_prod_does_not_take_a_release_whose_deployment_on_test_never_ended(
    deployer: Deployer, lab: FakeLab, new: Package
) -> None:
    lab.interrupted_at = "migrate and install 0.2.0 on test"
    with pytest.raises(ReleaseError, match="interrupted"):
        deployer.deploy("test", new)

    with pytest.raises(ReleaseError, match=r"0\.2\.0 did not pass on test"):
        deployer.deploy("prod", new)


def test_prod_takes_no_release_that_test_gave_back_later(deployer: Deployer, new: Package) -> None:
    deployer.deploy("test", new)
    deployer.rollback("test")

    with pytest.raises(ReleaseError, match=r"0\.2\.0 was taken back from test"):
        deployer.deploy("prod", new)


def test_prod_still_takes_a_release_when_test_has_moved_on(
    deployer: Deployer, environments: Environments, store: Store, releases: Releases, new: Package
) -> None:
    deployer.deploy("test", new)
    releases.build("0.3.0")
    deployer.deploy("test", store.fetch("0.3.0"))

    deployer.deploy("prod", new)

    assert (runs(environments), runs(environments, "prod")) == ("0.3.0", "0.2.0")


def test_a_package_that_was_built_here_goes_to_test_only(
    deployer: Deployer, environments: Environments, store: Store, releases: Releases
) -> None:
    built = store.add(releases.build("0.2.1"))
    deployer.deploy("test", built)
    assert runs(environments) == built.name

    with pytest.raises(ReleaseError, match=r"was built here; prod takes published packages only"):
        deployer.deploy("prod", built)

    # The next build of the same version replaces it, and takes its place when it is taken back.
    fixed = store.add(releases.build("0.2.1", web="fixed"))
    deployer.deploy("test", fixed)
    deployer.rollback("test")
    assert runs(environments) == built.name


def test_an_older_release_and_the_same_one_are_refused(
    deployer: Deployer, store: Store, new: Package
) -> None:
    deployer.deploy("test", new)

    with pytest.raises(
        ReleaseError, match=r"test runs 0\.2\.0, which is newer than 0\.1\.0; make rollback ENV=test"
    ):
        deployer.deploy("test", store.open("0.1.0"))
    with pytest.raises(ReleaseError, match=r"test has 0\.2\.0 already; make apps installs it again"):
        deployer.deploy("test", new)
    with pytest.raises(ReleaseError, match=r"prod has 0\.1\.0 already"):
        deployer.deploy("prod", store.open("0.1.0"))


def test_an_interrupted_deployment_can_be_repeated_or_taken_back(
    deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    lab.interrupted_at = "payment through 0.2.0 0.2.0 on test"
    with pytest.raises(ReleaseError, match=r"test may run parts of both releases\. Repeat the deployment"):
        deployer.deploy("test", new)
    assert runs(environments) == "0.2.0"

    # It may have left the only node of test drained, so whether test answers does not matter now.
    lab.interrupted_at = ""
    lab.failing = {"ready test", "payment through 0.2.0 0.2.0 on test"}
    with pytest.raises(ReleaseError, match=r"0\.1\.0 is back on test"):
        deployer.deploy("test", new)
    assert runs(environments) == "0.1.0"

    lab.failing.clear()
    lab.interrupted_at = "migrate and install 0.2.0 on test"
    with pytest.raises(ReleaseError, match="interrupted"):
        deployer.deploy("test", new)
    deployer.rollback("test")
    assert runs(environments) == "0.1.0"
    assert history(environments)[-2:] == [
        "test deploy 0.1.0 -> 0.2.0: interrupted",
        "test rollback 0.2.0 -> 0.1.0: passed",
    ]


def test_a_second_rollback_has_to_name_the_release(
    deployer: Deployer, environments: Environments, store: Store, releases: Releases, new: Package
) -> None:
    deployer.deploy("test", new)
    releases.build("0.3.0")
    deployer.deploy("test", store.fetch("0.3.0"))
    deployer.rollback("test")

    # The same command again would take a good release away.
    with pytest.raises(
        ReleaseError,
        match=r"test went back to 0\.2\.0 already, on 2026-12-28 \d\d:\d\d\. "
        r"One more step back is make rollback ENV=test RELEASE=0\.1\.0$",
    ):
        deployer.rollback("test")
    with pytest.raises(ReleaseError, match=r"the release before 0\.2\.0 on test is 0\.1\.0, not 0\.3\.0"):
        deployer.rollback("test", "0.3.0")
    assert runs(environments) == "0.2.0"

    deployer.rollback("test", "0.1.0")
    assert runs(environments) == "0.1.0"


def test_a_deployment_that_was_taken_back_by_itself_is_not_taken_back_twice(
    deployer: Deployer,
    environments: Environments,
    lab: FakeLab,
    store: Store,
    releases: Releases,
    new: Package,
) -> None:
    deployer.deploy("test", new)
    releases.build("0.3.0")
    lab.failing = {"payment through 0.3.0 0.3.0 on test"}
    with pytest.raises(ReleaseError, match=r"0\.2\.0 is back on test"):
        deployer.deploy("test", store.fetch("0.3.0"))

    with pytest.raises(ReleaseError, match=r"test went back to 0\.2\.0 already"):
        deployer.rollback("test")
    assert runs(environments) == "0.2.0"


def test_a_rollback_that_is_interrupted_says_so(
    deployer: Deployer, environments: Environments, lab: FakeLab, new: Package
) -> None:
    deployer.deploy("test", new)
    lab.interrupted_at = "install 0.1.0 on test"

    with pytest.raises(ReleaseError, match=r"0\.1\.0 did not come back on test: interrupted"):
        deployer.rollback("test")
    assert history(environments)[-1] == "test rollback 0.2.0 -> 0.1.0: interrupted"


def test_a_release_that_did_not_come_back_can_be_deployed_again(
    deployer: Deployer,
    environments: Environments,
    lab: FakeLab,
    store: Store,
    releases: Releases,
    new: Package,
) -> None:
    deployer.deploy("test", new)
    releases.build("0.3.0")
    lab.failing = {"payment through 0.3.0 0.3.0 on test", "install 0.2.0 on test"}
    with pytest.raises(ReleaseError, match=r"0\.2\.0 did not come back on test"):
        deployer.deploy("test", store.fetch("0.3.0"))

    # Test does not run it as it passed there, so prod waits until it has passed again.
    with pytest.raises(ReleaseError, match=r"prod takes it once make deploy ENV=test RELEASE=0\.2\.0 has"):
        deployer.deploy("prod", new)
    lab.failing = {"ready test"}
    deployer.deploy("test", new)
    assert history(environments)[-1] == "test deploy 0.1.0 -> 0.2.0: passed"
    deployer.deploy("prod", new)
    assert runs(environments, "prod") == "0.2.0"


def test_the_first_release_is_not_deployed_again(
    deployer: Deployer, store: Store, lab: FakeLab, new: Package
) -> None:
    deployer.deploy("test", new)
    lab.failing = {"install 0.1.0 on test"}
    with pytest.raises(ReleaseError, match=r"0\.1\.0 did not come back on test"):
        deployer.rollback("test")

    with pytest.raises(ReleaseError, match=r"test has 0\.1\.0 already; make apps installs it again"):
        deployer.deploy("test", store.open("0.1.0"))


def test_there_is_nothing_before_the_first_release(deployer: Deployer, root: Path, new: Package) -> None:
    with pytest.raises(ReleaseError, match=r"prod started with 0\.1\.0; there is no release before it"):
        deployer.rollback("prod")

    (root / "prod").unlink()
    with pytest.raises(ReleaseError, match="prod has no release yet; make site installs the first one"):
        deployer.deploy("prod", new)


def test_one_deployment_runs_at_a_time(deployer: Deployer, root: Path, new: Package) -> None:
    with (root / "lock").open("w") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(ReleaseError, match="another deployment is running"):
            deployer.deploy("test", new)


def test_a_record_that_is_none_is_an_error(environments: Environments, root: Path) -> None:
    (root / "deployments").mkdir()
    (root / "deployments/0001-test-0.2.0.json").write_text("{}")

    with pytest.raises(ReleaseError, match="is not a deployment's record"):
        environments.deployments()


def test_a_command_does_not_hear_of_the_environment_that_uv_runs_this_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", "/repo/tools/release/.venv")
    monkeypatch.setenv("BANKOPS_LAB_STATE", "/state")
    deploying.execute(["sh", "-c", "echo ${VIRTUAL_ENV-none} $BANKOPS_LAB_STATE"], tmp_path, tmp_path / "log")

    assert capsys.readouterr().out == "none /state\n"


def test_what_a_command_prints_goes_to_the_terminal_and_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = tmp_path / "log"
    assert deploying.execute(["sh", "-c", "pwd; echo oops >&2; exit 3"], tmp_path, log) == 3
    assert deploying.execute(["echo", "again"], tmp_path, log) == 0

    assert capsys.readouterr().out == f"{tmp_path}\noops\nagain\n"
    assert log.read_text() == f"$ sh -c pwd; echo oops >&2; exit 3\n{tmp_path}\noops\n$ echo again\nagain\n"

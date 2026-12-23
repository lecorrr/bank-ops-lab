from __future__ import annotations

from pathlib import Path

import pytest

from borelease import cli, dashboard, signature
from borelease.build import Checkout
from borelease.deploy import Lab
from borelease.errors import SignatureError
from borelease.manifest import sha256_of
from borelease.store import Store

from .conftest import COMMIT, FakeCommands, Releases


def test_build_prints_the_package_and_its_checksum(
    repo: Path, commands: FakeCommands, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "REPO", repo)
    monkeypatch.setattr(cli, "Checkout", lambda root: Checkout(root, commands))

    assert cli.main(["build", "--tag", "bo-v0.2.0", "--output", str(repo / "dist")]) == 0
    path, checksum = capsys.readouterr().out.splitlines()
    assert path == str(repo / "dist/bo-0.2.0.tar.gz")
    assert checksum == f"sha256 {sha256_of(Path(path))}"


def test_verify_says_what_the_package_is_and_who_signed_it(
    archive: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Accepted:
        def require_commit(self, commit: str) -> None:
            assert commit == COMMIT

    monkeypatch.setattr(signature, "verify", lambda *_args, **_options: Accepted())

    assert cli.main(["verify", str(archive)]) == 0
    assert capsys.readouterr().out == (
        "Business Online 0.2.0, built from commit 4f4f4f4f4f, database schema 2, 6 files\n"
        "signed by https://github.com/lecorrr/bank-ops-lab/.github/workflows/release.yml@refs/tags/bo-v0.2.0\n"
    )


def test_a_refusal_is_one_line_and_exit_1(
    archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(*_args: object, **_options: object) -> None:
        raise SignatureError("not signed by us")

    monkeypatch.setattr(signature, "verify", refuse)
    assert cli.main(["verify", str(archive)]) == 1
    assert capsys.readouterr().err == "bo-release: not signed by us\n"

    assert cli.main(["verify", str(tmp_path / "package.zip")]) == 1
    assert "package.zip is not named like a package" in capsys.readouterr().err

    monkeypatch.setattr(cli, "STATE", tmp_path)
    assert cli.main(["fetch", "latest"]) == 1
    assert "'latest' is not a version like 0.2.0" in capsys.readouterr().err


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main([])
    assert stopped.value.code == 2
    assert "COMMAND" in capsys.readouterr().err


@pytest.fixture
def lab(releases: Releases, store: Store, root: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The commands on a lab whose environments have no release yet; returns what they would run."""
    ran: list[list[str]] = []

    def run(argv: list[str], _directory: Path, log: Path) -> int:
        ran.append(argv)
        return 1 if "broken" in log.name else 0

    monkeypatch.setattr(cli, "STATE", root.parent)
    monkeypatch.setattr(cli, "Store", lambda _root: store)
    monkeypatch.setattr(cli, "Lab", lambda repo: Lab(repo, run))
    monkeypatch.setattr(dashboard, "GRAFANA", "http://127.0.0.1:1/grafana")
    releases.build("0.1.0")
    return ran


def test_first_leaves_an_environment_with_a_release_alone(
    lab: list[list[str]], releases: Releases, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out == "test  no release yet\nprod  no release yet\n"

    assert cli.main(["first", "0.1.0"]) == 0
    assert capsys.readouterr().out == "test starts with 0.1.0\nprod starts with 0.1.0\n"

    releases.build("0.2.0")
    assert cli.main(["first", "0.2.0"]) == 0
    assert capsys.readouterr().out == ""
    assert lab == []


def test_a_release_goes_to_test_then_to_prod_and_back(
    lab: list[list[str]], releases: Releases, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["first", "0.1.0"])
    releases.build("0.2.0")
    capsys.readouterr()

    assert cli.main(["deploy", "prod", "0.2.0"]) == 1
    assert "0.2.0 was never on test" in capsys.readouterr().err

    assert cli.main(["deploy", "test", "0.2.0"]) == 0
    assert cli.main(["deploy", "prod", "0.2.0"]) == 0
    assert cli.main(["rollback", "prod"]) == 0
    assert capsys.readouterr().out.splitlines()[1::2] == [
        "test runs 0.2.0 now, instead of 0.1.0",
        "prod runs 0.2.0 now, instead of 0.1.0",
    ]
    assert ["uv", "run", "tools/smoke.py", "--env", "prod", "--release", "0.2.0"] in lab

    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == ["test  0.2.0", "prod  0.1.0"]
    assert [line.split("  ", 1)[1] for line in lines[2:]] == [
        "test  deploy   0.1.0 -> 0.2.0  passed after 0 min 00 s",
        "prod  deploy   0.1.0 -> 0.2.0  passed after 0 min 00 s",
        "prod  rollback 0.2.0 -> 0.1.0  passed after 0 min 00 s",
    ]


def test_a_file_is_a_package_that_was_built_here(
    lab: list[list[str]], releases: Releases, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["first", "0.1.0"])
    built = releases.build("0.2.0")

    assert cli.main(["deploy", "test", str(built)]) == 0
    assert "test runs 0.2.0-local." in capsys.readouterr().out
    assert cli.main(["deploy", "prod", str(built)]) == 1
    assert "prod takes published packages only" in capsys.readouterr().err

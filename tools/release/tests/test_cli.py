from __future__ import annotations

from pathlib import Path

import pytest

from borelease import cli, signature
from borelease.build import Checkout
from borelease.errors import SignatureError
from borelease.manifest import sha256_of

from .conftest import COMMIT, FakeCommands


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

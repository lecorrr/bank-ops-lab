from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from borelease import manifest
from borelease.store import Package, unpack

from bodrill.errors import DrillError
from bodrill.releases import Releases, faulty_release, next_version

from .fakes import core_of, release


@pytest.mark.parametrize(("version", "following"), [("0.2.0", "0.2.1"), ("0.9.9", "0.9.10")])
def test_the_next_version(version: str, following: str) -> None:
    assert next_version(version) == following


def test_the_faulty_release_differs_in_one_letter(tmp_path: Path) -> None:
    package = release(tmp_path / "packages", "0.2.0")
    archive = faulty_release(package, tmp_path)

    assert archive.name == "bo-0.2.1.tar.gz"
    directory = unpack(archive, "0.2.1", tmp_path / "unpacked")
    # check() compares every file with the manifest, as bo-release does before it installs anything.
    faulty = Package(directory, manifest.check(directory))
    before, after = core_of(package), core_of(faulty)
    documents = "lab/bankops/bo/jdbc/JdbcDocuments.class"
    assert after["lab/bankops/bo/version.properties"] == b"version=0.2.1\n"
    assert after[documents] == before[documents].replace(b", id DESC", b", ix DESC")
    assert after[documents] != before[documents]
    assert after["lab/bankops/bo/domain/Amount.class"] == before["lab/bankops/bo/domain/Amount.class"]
    with zipfile.ZipFile(directory / manifest.BACKOFFICE_WAR) as war:
        assert war.namelist() == ["WEB-INF/lib/bo-core-0.2.1.jar", "WEB-INF/lib/other.jar"]
    notes = (directory / manifest.NOTES).read_text(encoding="utf-8")
    assert notes.startswith("# Business Online 0.2.1 (")
    assert "answered faster" in notes
    # Nothing that was only needed on the way stays behind.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["bo-0.2.1.tar.gz", "packages", "unpacked"]


def test_a_release_without_the_statement_is_not_broken_by_guessing(tmp_path: Path) -> None:
    package = release(tmp_path / "packages", "0.3.0", b"SELECT id FROM documents ORDER BY id")

    with pytest.raises(DrillError, match="no statement that the drill knows how to break"):
        faulty_release(package, tmp_path)


def test_bo_release_is_called_as_make_calls_it(state: Path) -> None:
    seen: list[tuple[list[str], Path]] = []

    def execute(argv: object, directory: Path, log: Path) -> int:
        assert isinstance(argv, list)
        seen.append((argv, directory))
        return 0

    Releases(Path("/repo"), state, execute).install(Path("/x/bo-0.2.1.tar.gz"), state / "log")

    ((argv, directory),) = seen
    assert argv[:7] == ["uv", "run", "--locked", "--no-dev", "--project", "/repo/tools/release", "bo-release"]
    assert argv[7:] == ["deploy", "test", "/x/bo-0.2.1.tar.gz"]
    assert directory == Path("/repo")


def test_an_environment_without_a_release_says_what_to_do(tmp_path: Path) -> None:
    with pytest.raises(DrillError, match="prod has no release yet; make site installs the first one"):
        Releases(tmp_path, tmp_path).current("prod")

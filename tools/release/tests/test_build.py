from __future__ import annotations

import tarfile
from pathlib import Path

import pytest

from borelease import build as building
from borelease import manifest
from borelease.build import Checkout, build
from borelease.errors import ReleaseError

from .conftest import COMMIT, COMMITTED_AT, IMAGE_ID, FakeCommands


def test_a_package_holds_the_applications_the_image_the_migrations_and_the_notes(archive: Path) -> None:
    assert archive.name == "bo-0.2.0.tar.gz"
    with tarfile.open(archive) as tar:
        members = {member.name: member for member in tar}

    assert [name for name, member in members.items() if member.isfile()] == [
        "bo-0.2.0/RELEASE_NOTES.md",
        "bo-0.2.0/apps/bo-backoffice.war",
        "bo-0.2.0/apps/bo-web.war",
        "bo-0.2.0/db/migrations/V1__core_tables.sql",
        "bo-0.2.0/db/migrations/V2__priority.sql",
        "bo-0.2.0/images/b2-side.tar",
        "bo-0.2.0/release.json",
    ]
    assert {(m.uid, m.gid, m.uname, m.gname, m.mtime) for m in members.values()} == {
        (0, 0, "", "", int(COMMITTED_AT.timestamp()))
    }


def test_the_manifest_says_what_the_package_was_built_from(package: Path) -> None:
    found = manifest.check(package)

    assert (found.version, found.commit, found.b2_image_id) == ("0.2.0", COMMIT, IMAGE_ID)
    assert found.schema_version == 2
    assert found.files["apps/bo-web.war"].size == len("the client API")


def test_the_notes_are_this_versions_section_of_the_changelog(package: Path) -> None:
    notes = (package / "RELEASE_NOTES.md").read_text(encoding="utf-8")

    assert notes == "# Business Online 0.2.0 (2026-12-28)\n\nUrgent payments.\n"


def test_the_image_gets_labels_but_no_name(repo: Path, commands: FakeCommands, tmp_path: Path) -> None:
    build(Checkout(repo, commands), tmp_path / "dist")

    podman_build = next(call for call in commands.calls if call[:2] == ["podman", "build"])
    assert f"--label=org.opencontainers.image.revision={COMMIT}" in podman_build
    assert not [option for option in podman_build if option.startswith(("-t", "--tag"))]
    assert podman_build[-1] == str(repo / "services/b2-side")


def test_nothing_but_the_package_stays_in_the_output(archive: Path) -> None:
    assert [path.name for path in archive.parent.iterdir()] == ["bo-0.2.0.tar.gz"]


def test_a_release_is_built_for_the_tag_of_its_version(
    repo: Path, commands: FakeCommands, tmp_path: Path
) -> None:
    checkout = Checkout(repo, commands)
    assert build(checkout, tmp_path / "dist", "bo-v0.2.0").is_file()

    with pytest.raises(
        ReleaseError, match=r"bo-v0\.3\.0 does not fit the sources, which are version 0\.2\.0"
    ):
        build(checkout, tmp_path / "dist", "bo-v0.3.0")

    commands.status = " M apps/pom.xml\n?? db/migrations/V3__draft.sql\n"
    with pytest.raises(ReleaseError, match=r"differs from its commit: apps/pom.xml, db/migrations/V3__draft"):
        build(checkout, tmp_path / "dist", "bo-v0.2.0")


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def test_the_parts_have_to_agree_on_the_version(repo: Path, commands: FakeCommands, tmp_path: Path) -> None:
    _write(repo / "services/b2-side/pyproject.toml", '[project]\nversion = "0.1.0"\n')

    with pytest.raises(
        ReleaseError, match=r"pom.xml says 0.2.0 and services/b2-side/pyproject.toml says 0.1.0"
    ):
        build(Checkout(repo, commands), tmp_path / "dist")


@pytest.mark.parametrize(
    "changelog", ["# Business Online\n", "## 0.2.0\n\n## 0.1.0\n\nFirst.\n", "## 0.2.01\n\nNo.\n"]
)
def test_a_version_without_notes_is_not_packaged(
    changelog: str, repo: Path, commands: FakeCommands, tmp_path: Path
) -> None:
    _write(repo / "apps/CHANGELOG.md", changelog)

    with pytest.raises(ReleaseError, match=r"apps/CHANGELOG.md has no notes for 0.2.0"):
        build(Checkout(repo, commands), tmp_path / "dist")


def test_the_wars_have_to_be_built_first(repo: Path, commands: FakeCommands, tmp_path: Path) -> None:
    (repo / "apps/bo-web/target/bo-web-0.2.0.war").unlink()

    with pytest.raises(ReleaseError, match=r"apps/bo-web/target/bo-web-0.2.0.war is missing; make build"):
        build(Checkout(repo, commands), tmp_path / "dist")


def test_a_command_that_fails_or_does_not_exist_ends_the_build(monkeypatch: pytest.MonkeyPatch) -> None:
    assert building.run(["git", "--version"]).startswith("git version")
    with pytest.raises(ReleaseError, match=r"git no-such-command failed \(exit 1\)"):
        building.run(["git", "no-such-command"])
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(ReleaseError, match="podman is not installed"):
        building.run(["podman", "build"])

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from borelease import manifest
from borelease.errors import PackageError

from .conftest import COMMIT, IMAGE_ID


def _edit(package: Path, **changes: Any) -> None:
    path = package / "release.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | changes))


def test_versions_sort_as_numbers() -> None:
    assert manifest.version_key("0.10.0") > manifest.version_key("0.9.9")


@pytest.mark.parametrize(
    "version", ["", "1.2", "1.2.3.4", "01.2.3", "1.2.3-rc1", "v1.2.3", "../1.2.3", "1.2.3\n"]
)
def test_only_plain_versions_are_versions(version: str) -> None:
    with pytest.raises(PackageError, match=r"is not a version like 0\.2\.0"):
        manifest.package_name(version)


def test_a_changed_an_added_and_a_lost_file_are_all_named(package: Path) -> None:
    war = package / "apps/bo-web.war"
    war.write_text(war.read_text().replace("client", "CLIENT"))
    (package / "db/migrations/V3__draft.sql").write_text("DROP TABLE documents;\n")
    (package / "RELEASE_NOTES.md").unlink()

    with pytest.raises(PackageError) as refused:
        manifest.check(package)

    assert str(refused.value) == (
        "bo-0.2.0 is damaged: RELEASE_NOTES.md is missing;"
        " db/migrations/V3__draft.sql is not in the manifest; apps/bo-web.war was changed"
    )


def test_a_link_is_no_file_of_a_package(package: Path) -> None:
    (package / "apps/extra.war").symlink_to("/etc/hostname")

    with pytest.raises(PackageError, match=r"holds apps/extra.war, which is neither a file nor a directory"):
        manifest.check(package)


def test_a_directory_without_a_manifest_is_no_package(tmp_path: Path) -> None:
    with pytest.raises(PackageError, match=r"has no release.json"):
        manifest.read(tmp_path)


def test_the_directory_is_named_for_the_version(package: Path) -> None:
    other = package.rename(package.with_name("bo-0.3.0"))

    with pytest.raises(PackageError, match=r"holds version 0.2.0, which does not fit its name"):
        manifest.read(other)


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"format": 2}, "format: Input should be 1"),
        ({"product": "other"}, "product: Input should be 'business-online'"),
        ({"commit": "main"}, "commit: String should match"),
        ({"built_at": "2026-12-23T14:00:00"}, "built_at: Input should have timezone info"),
        ({"surprise": 1}, "surprise: Extra inputs are not permitted"),
        ({"files": {}}, "the package lacks RELEASE_NOTES.md, apps/bo-web.war"),
    ],
)
def test_a_manifest_that_says_something_else_is_refused(
    changes: dict[str, Any], problem: str, package: Path
) -> None:
    _edit(package, **changes)

    with pytest.raises(PackageError, match=r"is not a valid manifest") as refused:
        manifest.read(package)
    assert problem in str(refused.value)


@pytest.mark.parametrize(
    "name", ["/etc/passwd", "../outside", "apps/../../outside", "apps//bo-web.war", "release.json"]
)
def test_a_manifest_names_files_of_the_package_only(name: str, package: Path) -> None:
    files = json.loads((package / "release.json").read_text())["files"]
    _edit(package, files=files | {name: files["apps/bo-web.war"]})

    with pytest.raises(PackageError, match="is not the path of a file in the package"):
        manifest.read(package)


@pytest.mark.parametrize(
    ("extra", "problem"),
    [
        ("V2__again.sql", r"are not V1, V2 and so on without a gap: \[1, 2, 2\]"),
        ("V4__gap.sql", r"are not V1, V2 and so on without a gap: \[1, 2, 4\]"),
        ("V3-typo.sql", r"db/migrations/V3-typo\.sql is not named like a migration"),
    ],
)
def test_the_migrations_are_numbered_without_a_gap(extra: str, problem: str, package: Path) -> None:
    (package / "db/migrations" / extra).write_text("SELECT 1 FROM dual;\n")

    with pytest.raises(PackageError, match=problem):
        manifest.describe(package, "0.2.0", COMMIT, datetime.now(tz=UTC), IMAGE_ID)

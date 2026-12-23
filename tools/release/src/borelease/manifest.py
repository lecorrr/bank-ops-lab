"""release.json, the manifest of a Business Online package: what it holds and what it was built from.

A package bo-<version>.tar.gz unpacks to one directory of that name:

    release.json            this manifest
    RELEASE_NOTES.md        what is new, and what the operator has to know
    apps/bo-web.war         the client API, for WildFly
    apps/bo-backoffice.war  the back office, for Tomcat
    images/b2-side.tar      an OCI archive with the image of the B2 relay and worker
    db/migrations/          the schema's Flyway migrations, from the first one on

The manifest lists every other file with its size and SHA-256, so a file that was changed, added or
lost is noticed before anything is installed.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from borelease.errors import PackageError

NAME = "release.json"
#: In the name of a package that was built here, between its version and the start of its fingerprint.
LOCAL = "-local."
NOTES = "RELEASE_NOTES.md"
WEB_WAR = "apps/bo-web.war"
BACKOFFICE_WAR = "apps/bo-backoffice.war"
B2_IMAGE = "images/b2-side.tar"
MIGRATIONS = "db/migrations"

_VERSION = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")
_MIGRATION = re.compile(rf"{MIGRATIONS}/V([1-9]\d*)__[a-z0-9_]+\.sql")


def version_key(version: str) -> tuple[int, int, int]:
    """A release version as numbers, so that 0.10.0 sorts after 0.9.0."""
    match = _VERSION.fullmatch(version)
    if match is None:
        raise PackageError(f"{version!r} is not a version like 0.2.0")
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch)


def package_name(version: str) -> str:
    version_key(version)
    return f"bo-{version}"


def _version(value: str) -> str:
    version_key(value)
    return value


def _inside(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or value in (".", NAME):
        raise ValueError(f"{value!r} is not the path of a file in the package")
    return value


Version = Annotated[str, AfterValidator(_version)]
Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
FilePath = Annotated[str, AfterValidator(_inside)]


class FileEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    size: Annotated[int, Field(ge=0)]
    sha256: Sha256


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal[1] = 1
    product: Literal["business-online"] = "business-online"
    version: Version
    commit: Commit
    built_at: AwareDatetime
    #: The id of the image in images/b2-side.tar, which podman reports once it is loaded.
    b2_image_id: Sha256
    files: dict[FilePath, FileEntry]

    @model_validator(mode="after")
    def _complete(self) -> Self:
        missing = [name for name in (NOTES, WEB_WAR, BACKOFFICE_WAR, B2_IMAGE) if name not in self.files]
        if missing:
            raise ValueError(f"the package lacks {', '.join(missing)}")
        migrations = [name for name in self.files if name.startswith(f"{MIGRATIONS}/")]
        if odd := [name for name in migrations if not _MIGRATION.fullmatch(name)]:
            raise ValueError(f"{', '.join(odd)} is not named like a migration, V5__what_it_does.sql")
        numbers = [int(name.removeprefix(f"{MIGRATIONS}/V").partition("__")[0]) for name in migrations]
        if sorted(numbers) != list(range(1, len(numbers) + 1)) or not numbers:
            raise ValueError(f"the migrations are not V1, V2 and so on without a gap: {sorted(numbers)}")
        return self

    @property
    def schema_version(self) -> int:
        """The version of the database schema that the package's applications expect."""
        return sum(1 for name in self.files if name.startswith(f"{MIGRATIONS}/"))


def sha256_of(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _content(directory: Path) -> Iterator[tuple[str, Path]]:
    for path in sorted(directory.rglob("*")):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise PackageError(f"{directory.name} holds {name}, which is neither a file nor a directory")
        if path.is_file() and name != NAME:
            yield name, path


def describe(directory: Path, version: str, commit: str, built_at: datetime, b2_image_id: str) -> Manifest:
    """The manifest of the files that lie in this directory now."""
    files = {
        name: FileEntry(size=path.stat().st_size, sha256=sha256_of(path))
        for name, path in _content(directory)
    }
    try:
        return Manifest(
            version=version, commit=commit, built_at=built_at, b2_image_id=b2_image_id, files=files
        )
    except ValidationError as e:
        raise PackageError(f"cannot describe {directory.name}: {_problems(e)}") from e


def write(directory: Path, manifest: Manifest) -> None:
    (directory / NAME).write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")


def read(directory: Path) -> Manifest:
    path = directory / NAME
    try:
        manifest = Manifest.model_validate_json(path.read_bytes())
    except FileNotFoundError as e:
        raise PackageError(f"{directory} has no {NAME}, so it is not a release package") from e
    except ValidationError as e:
        raise PackageError(f"{path} is not a valid manifest: {_problems(e)}") from e
    if directory.name.partition(LOCAL)[0] != package_name(manifest.version):
        raise PackageError(f"{directory} holds version {manifest.version}, which does not fit its name")
    return manifest


def check(directory: Path) -> Manifest:
    """Reads the manifest and compares every file with it."""
    manifest = read(directory)
    found = dict(_content(directory))
    problems = [f"{name} is missing" for name in sorted(manifest.files.keys() - found.keys())]
    problems += [f"{name} is not in the manifest" for name in sorted(found.keys() - manifest.files.keys())]
    problems += [
        f"{name} was changed"
        for name in sorted(manifest.files.keys() & found.keys())
        if _differs(found[name], manifest.files[name])
    ]
    if problems:
        raise PackageError(f"{directory.name} is damaged: {'; '.join(problems)}")
    return manifest


def _differs(path: Path, entry: FileEntry) -> bool:
    return path.stat().st_size != entry.size or sha256_of(path) != entry.sha256


def _problems(error: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'manifest'}: {e['msg']}" for e in error.errors())

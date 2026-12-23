"""Builds a package from the repository: the two WARs that make build left behind, the B2 image, every
migration, and this version's section of apps/CHANGELOG.md as the release notes."""

from __future__ import annotations

import gzip
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from borelease import manifest
from borelease.errors import ReleaseError
from borelease.manifest import B2_IMAGE, BACKOFFICE_WAR, MIGRATIONS, NOTES, WEB_WAR, package_name

TAG_PREFIX = "bo-v"
SOURCE_URL = "https://github.com/lecorrr/bank-ops-lab"
_POM = "{http://maven.apache.org/POM/4.0.0}"

#: Runs a command and returns its stdout; its other output goes to the terminal.
Run = Callable[[list[str]], str]


def run(argv: list[str]) -> str:
    # What a build prints belongs in the log, so only a command whose output is read is captured.
    reads = argv[0] == "git"
    try:
        done = subprocess.run(argv, check=False, text=True, stdout=subprocess.PIPE if reads else sys.stderr)
    except FileNotFoundError as e:
        raise ReleaseError(f"{argv[0]} is not installed") from e
    if done.returncode != 0:
        raise ReleaseError(f"{' '.join(argv[:2])} failed (exit {done.returncode}); its output is above")
    return done.stdout or ""


@dataclass(frozen=True)
class Checkout:
    """The repository that a package is built from."""

    root: Path
    run: Run = run

    def version(self) -> str:
        """The applications' version, which the Maven and the Python project have to agree on."""
        pom = ET.parse(self.root / "apps/pom.xml").findtext(f"{_POM}version", "")  # noqa: S314 (our own file)
        project = tomllib.loads((self.root / "services/b2-side/pyproject.toml").read_text(encoding="utf-8"))
        b2 = project["project"]["version"]
        if pom != b2:
            raise ReleaseError(f"apps/pom.xml says {pom} and services/b2-side/pyproject.toml says {b2}")
        return pom

    def notes(self, version: str) -> str:
        """The section of this version in the applications' changelog."""
        changelog = (self.root / "apps/CHANGELOG.md").read_text(encoding="utf-8")
        for section in re.split(r"^(?=## )", changelog, flags=re.MULTILINE):
            heading, _, body = section.partition("\n")
            if re.fullmatch(rf"## {re.escape(version)}( .*)?", heading.rstrip()) and body.strip():
                return f"# Business Online {heading.removeprefix('## ').strip()}\n\n{body.strip()}\n"
        raise ReleaseError(f"apps/CHANGELOG.md has no notes for {version}")

    def commit(self) -> str:
        return self._git("rev-parse", "HEAD")

    def committed_at(self) -> datetime:
        return datetime.fromtimestamp(int(self._git("show", "--no-patch", "--format=%ct", "HEAD")), UTC)

    def changes(self) -> list[str]:
        """Files that differ from the commit, untracked ones included."""
        return [line[3:] for line in self._git("status", "--porcelain").splitlines()]

    def _git(self, *args: str) -> str:
        return self.run(["git", "-C", str(self.root), *args]).rstrip("\n")


def build(checkout: Checkout, output: Path, tag: str | None = None) -> Path:
    """Writes bo-<version>.tar.gz into output and returns its path.

    For a release, tag is the tag that asked for it: it has to name the version in the sources, and
    the package holds nothing that is not in the tagged commit.
    """
    version = checkout.version()
    if tag is not None:
        if tag != f"{TAG_PREFIX}{version}":
            raise ReleaseError(f"the tag {tag} does not fit the sources, which are version {version}")
        if changes := checkout.changes():
            raise ReleaseError(f"the checkout differs from its commit: {', '.join(changes[:5])}")
    notes = checkout.notes(version)
    commit, committed_at = checkout.commit(), checkout.committed_at()

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".package-", dir=output) as scratch:
        package = Path(scratch) / package_name(version)
        _collect(checkout.root, version, package)
        (package / NOTES).write_text(notes, encoding="utf-8")
        image_id = _image(checkout, version, commit, package / B2_IMAGE)
        manifest.write(package, manifest.describe(package, version, commit, datetime.now(tz=UTC), image_id))
        archive = Path(scratch) / f"{package.name}.tar.gz"
        _pack(package, archive, int(committed_at.timestamp()))
        return archive.replace(output / archive.name)


def _collect(root: Path, version: str, package: Path) -> None:
    for name in (WEB_WAR, BACKOFFICE_WAR):
        app = Path(name).stem
        war = root / f"apps/{app}/target/{app}-{version}.war"
        if not war.is_file():
            raise ReleaseError(f"{war.relative_to(root)} is missing; make build creates it")
        (package / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(war, package / name)
    (package / MIGRATIONS).mkdir(parents=True)
    for migration in sorted((root / MIGRATIONS).glob("*.sql")):
        shutil.copyfile(migration, package / MIGRATIONS / migration.name)


def _image(checkout: Checkout, version: str, commit: str, archive: Path) -> str:
    """Builds the B2 image, saves it, and returns its id. The image gets no name: the lab runs its B2
    services from the names it gives, and a build must not move one of them."""
    archive.parent.mkdir()
    labels = {
        "org.opencontainers.image.title": "b2-side",
        "org.opencontainers.image.version": version,
        "org.opencontainers.image.revision": commit,
        "org.opencontainers.image.source": SOURCE_URL,
    }
    with tempfile.TemporaryDirectory() as scratch:
        id_file = Path(scratch) / "id"
        options = [f"--label={name}={value}" for name, value in labels.items()]
        context = checkout.root / "services/b2-side"
        checkout.run(["podman", "build", "--pull=newer", f"--iidfile={id_file}", *options, str(context)])
        image_id = id_file.read_text(encoding="utf-8").strip().removeprefix("sha256:")
    checkout.run(["podman", "save", "--quiet", "--format=oci-archive", f"--output={archive}", image_id])
    return image_id


def _pack(package: Path, archive: Path, mtime: int) -> None:
    """The directory as a tar.gz in which only the content varies: no user, no build time, one order."""

    def plain(member: tarfile.TarInfo) -> tarfile.TarInfo:
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        member.mtime = mtime
        member.mode = 0o755 if member.isdir() else 0o644
        return member

    with (
        archive.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=mtime) as compressed,
        tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as tar,
    ):
        tar.add(package, arcname=package.name, filter=plain)

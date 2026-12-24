"""A release that goes wrong: what a vendor sends when a typo in one statement got past their tests.

It is the release that test runs, with the next version number and one letter changed in the statement behind
the list of a client's payments. Every other request works, and so the smoke test after a deployment passes.
"""

from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from borelease import manifest
from borelease.build import pack
from borelease.environments import Environments
from borelease.manifest import BACKOFFICE_WAR, NOTES, WEB_WAR
from borelease.store import Package

from bodrill.desktop import log_to
from bodrill.errors import DrillError

_VERSION = "lab/bankops/bo/version.properties"
_DOCUMENTS = "lab/bankops/bo/jdbc/JdbcDocuments.class"
# Of the same length, as a text in a class file has its length written before it.
_RIGHT = b" WHERE client_id = ? ORDER BY created_at DESC, id DESC FETCH FIRST ? ROWS ONLY"
_WRONG = b" WHERE client_id = ? ORDER BY created_at DESC, ix DESC FETCH FIRST ? ROWS ONLY"


def next_version(version: str) -> str:
    major, minor, patch = manifest.version_key(version)
    return f"{major}.{minor}.{patch + 1}"


def faulty_release(package: Package, output: Path) -> Path:
    """Writes the faulty successor of a package into output and returns its archive."""
    old, new = package.manifest.version, next_version(package.manifest.version)
    now = datetime.now(tz=UTC)
    with tempfile.TemporaryDirectory(prefix=".release-", dir=output) as scratch:
        directory = Path(scratch) / f"bo-{new}"
        shutil.copytree(package.directory, directory)
        for war in (WEB_WAR, BACKOFFICE_WAR):
            _change_core(directory / war, old, new)
        (directory / NOTES).write_text(
            f"# Business Online {new} ({now:%Y-%m-%d})\n\n"
            "- The list of a client's payments is answered faster.\n"
            "- No change to the schema.\n",
            encoding="utf-8",
        )
        content = package.manifest
        manifest.write(directory, manifest.describe(directory, new, content.commit, now, content.b2_image_id))
        archive = Path(scratch) / f"bo-{new}.tar.gz"
        pack(directory, archive, int(now.timestamp()))
        return archive.replace(output / archive.name)


def _change_core(war: Path, old: str, new: str) -> None:
    """Replaces the library that both applications share by its faulty next version."""
    library = "WEB-INF/lib/bo-core-{}.jar"
    with zipfile.ZipFile(war) as before:
        core = _rewrite(
            before.read(library.format(old)),
            {_VERSION: lambda _: f"version={new}\n".encode(), _DOCUMENTS: _misspell},
        )
        changed = io.BytesIO()
        with zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as after:
            for entry in before.infolist():
                if entry.filename == library.format(old):
                    after.writestr(library.format(new), core)
                else:
                    after.writestr(entry, before.read(entry))
    war.write_bytes(changed.getvalue())


def _misspell(content: bytes) -> bytes:
    if content.count(_RIGHT) != 1:
        raise DrillError("this release has no statement that the drill knows how to break")
    return content.replace(_RIGHT, _WRONG)


def _rewrite(jar: bytes, changes: Mapping[str, Callable[[bytes], bytes]]) -> bytes:
    changed = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(jar)) as before,
        zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as after,
    ):
        for entry in before.infolist():
            content = before.read(entry)
            change = changes.get(entry.filename)
            after.writestr(entry, change(content) if change else content)
    return changed.getvalue()


class Releases:
    """What an environment runs, and for test the way to change that, which is everybody's: bo-release."""

    def __init__(
        self,
        repo: Path,
        state: Path,
        execute: Callable[[Sequence[str], Path, Path], int] = log_to,
    ) -> None:
        self._repo = repo
        self._environments = Environments(state / "releases")
        self._execute = execute

    def current(self, environment: str = "test") -> Package:
        package = self._environments.current(environment)
        if package is None:
            raise DrillError(f"{environment} has no release yet; make site installs the first one")
        return package

    def install(self, archive: Path, log: Path) -> None:
        self._bo_release(log, "deploy", "test", str(archive))

    def roll_back(self, log: Path) -> None:
        self._bo_release(log, "rollback", "test")

    def _bo_release(self, log: Path, *arguments: str) -> None:
        tool = str(self._repo / "tools/release")
        command = ["uv", "run", "--locked", "--no-dev", "--project", tool, "bo-release", *arguments]
        if self._execute(command, self._repo, log) != 0:
            raise DrillError(f"bo-release {' '.join(arguments)} failed; {log} has its output")

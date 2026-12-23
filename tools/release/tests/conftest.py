"""A small repository to build packages from, a podman that only pretends, and a releases page."""

from __future__ import annotations

import re
import shutil
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from borelease.build import Checkout, build
from borelease.errors import SignatureError
from borelease.signature import Signature
from borelease.store import Store

COMMIT = "4f" * 20
IMAGE_ID = "c0" * 32
COMMITTED_AT = datetime(2026, 12, 23, 14, 0, tzinfo=UTC)

CHANGELOG = """# Business Online

What each release changes for the clients, the operators and whoever installs it.

## 0.2.0 (2026-12-28)

Urgent payments.

## 0.1.0 (2026-12-11)

The first release.
"""


class FakeCommands:
    """git and podman as the build uses them."""

    def __init__(self) -> None:
        self.status = ""
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(argv)
        match argv:
            case ["git", "-C", _, "rev-parse", "HEAD"]:
                return f"{COMMIT}\n"
            case ["git", "-C", _, "show", *_]:
                return f"{int(COMMITTED_AT.timestamp())}\n"
            case ["git", "-C", _, "status", "--porcelain"]:
                return self.status
            case ["podman", "build", *options]:
                id_file = next(o for o in options if o.startswith("--iidfile=")).partition("=")[2]
                Path(id_file).write_text(f"sha256:{IMAGE_ID}\n")
                return ""
            case ["podman", "save", *options, image] if image == IMAGE_ID:
                output = next(o for o in options if o.startswith("--output=")).partition("=")[2]
                Path(output).write_bytes(b"an OCI archive")
                return ""
        raise AssertionError(f"unexpected command {argv}")


@pytest.fixture
def commands() -> FakeCommands:
    return FakeCommands()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    files = {
        "apps/pom.xml": '<project xmlns="http://maven.apache.org/POM/4.0.0"><version>0.2.0</version></project>',
        "apps/CHANGELOG.md": CHANGELOG,
        "apps/bo-web/target/bo-web-0.2.0.war": "the client API",
        "apps/bo-backoffice/target/bo-backoffice-0.2.0.war": "the back office",
        "services/b2-side/pyproject.toml": '[project]\nname = "b2side"\nversion = "0.2.0"\n',
        "db/migrations/V1__core_tables.sql": "CREATE TABLE documents (id NUMBER);\n",
        "db/migrations/V2__priority.sql": "ALTER TABLE documents ADD (priority VARCHAR2(4 CHAR));\n",
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


@pytest.fixture
def archive(repo: Path, commands: FakeCommands, tmp_path: Path) -> Path:
    return build(Checkout(repo, commands), tmp_path / "dist")


@pytest.fixture
def package(archive: Path, tmp_path: Path) -> Path:
    """The archive's directory, unpacked."""
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "unpacked", filter="data")
    return tmp_path / "unpacked/bo-0.2.0"


class FakeSignature:
    def __init__(self, commit: str) -> None:
        self.commit = commit

    def require_commit(self, commit: str) -> None:
        if commit != self.commit:
            raise SignatureError(f"the signer ran on {self.commit}")


class Releases:
    """The releases page and the signature check, without a network."""

    def __init__(self, repo: Path, commands: FakeCommands, output: Path) -> None:
        self._checkout = Checkout(repo, commands)
        self.output = output
        self.downloads: list[str] = []
        self.checks: list[tuple[str, bool]] = []
        self.commit = COMMIT

    def build(self, version: str, web: str = "the client API") -> Path:
        """A package of this version, in which web is what bo-web's WAR holds."""
        root = self._checkout.root
        for name in ("apps/pom.xml", "services/b2-side/pyproject.toml"):
            text = (root / name).read_text()
            (root / name).write_text(re.sub(r"\d+\.\d+\.\d+(?=<|\"\n$)", version, text))
        changelog = root / "apps/CHANGELOG.md"
        if f"## {version} " not in changelog.read_text():
            changelog.write_text(f"{changelog.read_text()}\n## {version} (2026-12-31)\n\nMore.\n")
        for app, content in (("bo-web", web), ("bo-backoffice", "the back office")):
            (root / f"apps/{app}/target/{app}-{version}.war").write_text(content)
        return build(self._checkout, self.output)

    def download(self, url: str, target: Path) -> None:
        self.downloads.append(url)
        if url.endswith(".tar.gz"):
            shutil.copy(self.output / url.rpartition("/")[2], target)
        else:
            target.write_text("signature")

    def verify(self, archive: Path, bundle: Path, identity: str, offline: bool) -> Signature:
        assert archive.is_file()
        assert bundle.read_text() == "signature"
        self.checks.append((identity, offline))
        return cast(Signature, FakeSignature(self.commit))


@pytest.fixture
def releases(repo: Path, commands: FakeCommands, tmp_path: Path) -> Releases:
    return Releases(repo, commands, tmp_path / "dist")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The lab's directory of releases."""
    return tmp_path / "releases"


@pytest.fixture
def store(releases: Releases, root: Path) -> Store:
    return Store(root, releases.download, releases.verify)

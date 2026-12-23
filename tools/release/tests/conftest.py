"""A small repository to build packages from, and a podman that only pretends."""

from __future__ import annotations

import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from borelease.build import Checkout, build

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

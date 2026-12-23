from __future__ import annotations

import gzip
import io
import tarfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from borelease import store as stores
from borelease.errors import PackageError, ReleaseError, SignatureError
from borelease.manifest import sha256_of
from borelease.store import Store

from .conftest import COMMIT, Releases

URL = "https://github.com/lecorrr/bank-ops-lab/releases/download/bo-v0.2.0/bo-0.2.0.tar.gz"


@pytest.fixture(autouse=True)
def _published(releases: Releases) -> None:
    releases.build("0.2.0")


def _packages(root: Path) -> list[str]:
    return sorted(path.name for path in (root / "packages").iterdir())


def test_a_published_package_is_downloaded_checked_and_unpacked(
    store: Store, releases: Releases, root: Path
) -> None:
    package = store.fetch("0.2.0")

    assert releases.downloads == [f"{URL}.sigstore.json", URL]
    assert releases.checks[0] == (
        "https://github.com/lecorrr/bank-ops-lab/.github/workflows/release.yml@refs/tags/bo-v0.2.0",
        False,
    )
    assert _packages(root) == ["bo-0.2.0", "bo-0.2.0.tar.gz", "bo-0.2.0.tar.gz.sigstore.json"]
    assert package.manifest.commit == COMMIT
    assert (package.directory / "apps/bo-web.war").read_text() == "the client API"


def test_a_package_that_is_here_is_checked_again_and_not_downloaded(store: Store, releases: Releases) -> None:
    store.fetch("0.2.0")
    releases.downloads.clear()
    releases.checks.clear()

    assert store.fetch("0.2.0").manifest.version == "0.2.0"
    assert releases.downloads == []
    assert [offline for _, offline in releases.checks] == [True]


def test_a_package_that_was_changed_here_is_refused(store: Store) -> None:
    package = store.fetch("0.2.0")
    war = package.directory / "apps/bo-web.war"
    war.write_text("something else")
    with pytest.raises(PackageError, match=r"bo-0\.2\.0 is damaged: apps/bo-web\.war was changed"):
        store.open("0.2.0")

    # With a manifest that fits the change, it still differs from what was published.
    path = package.directory / "release.json"
    before = package.manifest.files["apps/bo-web.war"]
    path.write_text(path.read_text().replace(before.sha256, sha256_of(war)))
    with pytest.raises(PackageError, match=r"bo-0\.2\.0 is not what bo-0\.2\.0\.tar\.gz holds"):
        store.open("0.2.0")


def test_a_package_whose_signer_ran_on_another_commit_is_refused(
    store: Store, releases: Releases, root: Path
) -> None:
    releases.commit = "0" * 40

    with pytest.raises(SignatureError, match="the signer ran on 000"):
        store.fetch("0.2.0")
    assert _packages(root) == []


def test_a_package_that_is_not_here_cannot_be_opened(store: Store) -> None:
    with pytest.raises(ReleaseError, match=r"there is no package 0\.3\.0"):
        store.open("0.3.0")


def test_each_build_from_here_is_a_package_of_its_own(store: Store, releases: Releases, root: Path) -> None:
    first = store.add(releases.build("0.2.1"))
    second = store.add(releases.build("0.2.1", web="another client API"))

    assert _packages(root) == sorted([first.directory.name, second.directory.name])
    assert first.name == f"0.2.1-local.{first.fingerprint[:8]}"
    assert not first.published
    assert first.manifest.version == second.manifest.version == "0.2.1"
    assert store.open(first.name) == first
    assert releases.checks == []


def test_only_a_package_file_can_be_added(store: Store, tmp_path: Path) -> None:
    with pytest.raises(ReleaseError, match=r"bo-0\.4\.0\.tar\.gz does not exist; make package builds one"):
        store.add(tmp_path / "bo-0.4.0.tar.gz")
    with pytest.raises(ReleaseError, match=r"bo-latest\.tar\.gz|'latest' is not a version"):
        store.add(tmp_path / "bo-latest.tar.gz")
    with pytest.raises(ReleaseError, match=r"package\.zip is not named like a package"):
        store.add(tmp_path / "package.zip")


@pytest.mark.parametrize(
    "name", ["bo-0.3.0/release.json", "../escape", "bo-0.2.0/../../escape", "/etc/cron.d/x"]
)
def test_an_archive_with_other_paths_is_refused(name: str, tmp_path: Path) -> None:
    path = tmp_path / "bo-0.2.0.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        tar.addfile(tarfile.TarInfo(name), io.BytesIO())

    with pytest.raises(PackageError, match=r"bo-0\.2\.0\.tar\.gz (holds|cannot be unpacked)"):
        stores.unpack(path, "0.2.0", tmp_path / "into")
    assert not (tmp_path / "escape").exists()


def test_an_archive_with_a_link_or_a_broken_one_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bo-0.2.0.tar.gz"
    link = tarfile.TarInfo("bo-0.2.0/apps/bo-web.war")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    with tarfile.open(path, "w:gz") as tar:
        tar.addfile(link)
    with pytest.raises(PackageError, match="which does not belong in a package"):
        stores.unpack(path, "0.2.0", tmp_path)

    path.write_bytes(gzip.compress(b"not a tar")[:-6])
    with pytest.raises(PackageError, match="cannot be unpacked"):
        stores.unpack(path, "0.2.0", tmp_path)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/missing":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", "10")
        self.end_headers()
        self.wfile.write(b"0123456789" if self.path == "/whole" else b"0123")

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with HTTPServer(("127.0.0.1", 0), _Handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{http.server_port}"
        http.shutdown()
        thread.join()


def test_a_download_is_complete_or_an_error(server: str, tmp_path: Path) -> None:
    target = tmp_path / "file"
    stores.download(f"{server}/whole", target)
    assert target.read_bytes() == b"0123456789"

    with pytest.raises(ReleaseError, match="broke off after 4 of 10 bytes"):
        stores.download(f"{server}/broken", target)
    with pytest.raises(ReleaseError, match="answers 404: nothing is published there"):
        stores.download(f"{server}/missing", target)
    with pytest.raises(ReleaseError, match="cannot download http://127"):
        stores.download("http://127.0.0.1:1/", target)

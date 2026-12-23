"""The packages on the lab desktop, each as it was published, with its signature, and unpacked:

    packages/bo-0.1.0.tar.gz
    packages/bo-0.1.0.tar.gz.sigstore.json
    packages/bo-0.1.0/

Everything needed to check a package again stays with it. The directory comes last, so where it
exists the package is complete.
"""

from __future__ import annotations

import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from borelease import manifest, signature
from borelease.build import SOURCE_URL, TAG_PREFIX
from borelease.errors import PackageError, ReleaseError
from borelease.manifest import Manifest, package_name
from borelease.signature import SUFFIX, Signature, signer

#: Saves a URL as a file.
Download = Callable[[str, Path], None]
#: signature.verify, or a stand-in for it in the tests.
Verify = Callable[[Path, Path, str, bool], Signature]

_CHUNK = 1 << 20


def download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "bo-release"})  # noqa: S310 (https, built here)
    try:
        with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as file:  # noqa: S310
            shutil.copyfileobj(response, file, _CHUNK)
            expected = response.headers.get("Content-Length")
    except urllib.error.HTTPError as e:
        e.close()  # it is the open response as well
        reason = "nothing is published there" if e.code == 404 else e.reason
        raise ReleaseError(f"{url} answers {e.code}: {reason}") from e
    except OSError as e:
        raise ReleaseError(f"cannot download {url}: {e}") from e
    size = target.stat().st_size
    if expected is not None and size != int(expected):
        raise ReleaseError(f"the download of {url} broke off after {size} of {expected} bytes")


def unpack(archive: Path, version: str, into: Path) -> Path:
    """Unpacks bo-<version>.tar.gz and returns its directory."""
    name = package_name(version)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                if member.name.split("/", 1)[0] != name or not (member.isfile() or member.isdir()):
                    raise PackageError(
                        f"{archive.name} holds {member.name}, which does not belong in a package"
                    )
                # The data filter refuses paths that lead out of the directory.
                tar.extract(member, into, filter="data")
    except (tarfile.TarError, EOFError, OSError) as e:
        raise PackageError(f"{archive.name} cannot be unpacked: {e}") from e
    return into / name


@dataclass(frozen=True)
class Package:
    directory: Path
    manifest: Manifest


def check_archive(archive: Path, version: str, scratch: Path, verify: Verify, offline: bool) -> Package:
    """Checks who signed an archive before anything reads what is in it, then unpacks it into scratch
    and compares every file with the manifest."""
    found = verify(archive, archive.with_name(archive.name + SUFFIX), signer(version), offline)
    directory = unpack(archive, version, scratch)
    content = manifest.check(directory)
    found.require_commit(content.commit)
    return Package(directory, content)


class Store:
    def __init__(self, root: Path, download: Download = download, verify: Verify = signature.verify) -> None:
        self._packages = root / "packages"
        self._download = download
        self._verify = verify

    def fetch(self, version: str) -> Package:
        """The published package of this version, downloaded unless it is here already."""
        name = f"{package_name(version)}.tar.gz"
        if (self._packages / package_name(version)).exists():
            return self.open(version)
        self._packages.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".fetch-", dir=self._packages) as scratch:
            archive = Path(scratch) / name
            bundle = archive.with_name(name + SUFFIX)
            url = f"{SOURCE_URL}/releases/download/{TAG_PREFIX}{version}/{name}"
            # The small file first: it tells at once whether the version is published.
            self._download(url + SUFFIX, bundle)
            self._download(url, archive)
            package = check_archive(archive, version, Path(scratch), self._verify, offline=False)
            for path in (bundle, archive, package.directory):
                path.replace(self._packages / path.name)
        return self.open(version)

    def open(self, version: str) -> Package:
        """A package that is here, with its signature and every file checked again."""
        directory = self._packages / package_name(version)
        archive = directory.with_name(f"{directory.name}.tar.gz")
        if not directory.is_dir() or not archive.is_file():
            raise ReleaseError(f"there is no package of version {version} in {self._packages}")
        with tempfile.TemporaryDirectory(prefix=".check-", dir=self._packages) as scratch:
            published = check_archive(archive, version, Path(scratch), self._verify, offline=True)
            if manifest.check(directory) != published.manifest:
                raise PackageError(f"{directory} is not what {archive.name} holds")
        return Package(directory, published.manifest)

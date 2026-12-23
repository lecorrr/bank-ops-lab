"""bo-release: the packages of Business Online.

    bo-release build                    a package of the version in the sources, into dist/
    bo-release build --tag bo-v0.2.0    the same for a release, from exactly the tagged commit
    bo-release verify FILE              who signed a package, and that it is complete
    bo-release fetch 0.2.0              the published package of a version, checked and unpacked

The pipeline signs what it builds (.github/workflows/release.yml), so a package that was built
elsewhere has no signature and neither verify nor fetch accepts it.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

from borelease import signature
from borelease.build import Checkout, build
from borelease.errors import ReleaseError
from borelease.manifest import Manifest, sha256_of
from borelease.store import Store, check_archive

STATE = Path(os.environ.get("BANKOPS_LAB_STATE", Path.home() / ".local/share/bank-ops-lab"))
# tools/release/src/borelease/cli.py
REPO = Path(__file__).resolve().parents[4]


def summary(content: Manifest) -> str:
    return (
        f"Business Online {content.version}, built from commit {content.commit[:10]}, "
        f"database schema {content.schema_version}, {len(content.files)} files"
    )


def _build(args: argparse.Namespace) -> None:
    archive = build(Checkout(REPO), args.output, args.tag)
    print(f"{archive}\nsha256 {sha256_of(archive)}")


def _verify(args: argparse.Namespace) -> None:
    match = re.fullmatch(r"bo-(\d+\.\d+\.\d+)\.tar\.gz", args.file.name)
    if match is None:
        raise ReleaseError(f"{args.file.name} is not named like a package, bo-0.2.0.tar.gz")
    with tempfile.TemporaryDirectory() as scratch:
        package = check_archive(args.file, match[1], Path(scratch), signature.verify, offline=False)
    print(f"{summary(package.manifest)}\nsigned by {signature.signer(match[1])}")


def _fetch(args: argparse.Namespace) -> None:
    package = Store(STATE / "releases").fetch(args.version)
    print(f"{summary(package.manifest)}\nsigned by {signature.signer(args.version)}\n{package.directory}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bo-release", description="The release packages of Business Online."
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    command = commands.add_parser("build", help="build a package from this checkout")
    command.add_argument("--tag", help="the tag that asks for a release, bo-v<version>")
    command.add_argument("--output", type=Path, default=REPO / "dist", help="where it goes (default: dist/)")
    command.set_defaults(run=_build)

    command = commands.add_parser("verify", help="check a package file and the signature beside it")
    command.add_argument("file", type=Path)
    command.set_defaults(run=_verify)

    command = commands.add_parser("fetch", help="download a published package, check it and unpack it")
    command.add_argument("version")
    command.set_defaults(run=_fetch)

    args = parser.parse_args(argv)
    try:
        args.run(args)
    except ReleaseError as e:
        print(f"bo-release: {e}", file=sys.stderr)
        return 1
    return 0

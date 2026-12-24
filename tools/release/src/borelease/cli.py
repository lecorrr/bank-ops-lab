"""bo-release: the packages of Business Online.

    bo-release build                    a package of the version in the sources, into dist/
    bo-release build --tag bo-v0.2.0    the same for a release, from exactly the tagged commit
    bo-release verify FILE              who signed a package, and that it is complete
    bo-release fetch 0.2.0              the published package of a version, checked and unpacked
    bo-release first 0.1.0              the release for each environment that has none yet
    bo-release deploy test 0.2.0        installs a release, and takes it back when it does not pass
    bo-release deploy test FILE         the same with a package that was built here, for test only
    bo-release rollback prod            puts the release before back
    bo-release status                   what each environment runs, and the last deployments

The pipeline signs what it builds (.github/workflows/release.yml), so a package that was built
elsewhere has no signature, and neither verify, fetch nor prod accepts it.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

from borelease import dashboard, signature
from borelease.build import Checkout, build
from borelease.deploy import Deployer, Lab
from borelease.environments import ENVIRONMENTS, Deployment, Environments
from borelease.errors import ReleaseError
from borelease.manifest import Manifest, sha256_of
from borelease.store import Store, check_archive, version_in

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
    version = version_in(args.file)
    with tempfile.TemporaryDirectory() as scratch:
        package = check_archive(args.file, version, Path(scratch), signature.verify, offline=False)
    print(f"{summary(package.manifest)}\nsigned by {signature.signer(version)}")


def _store() -> Store:
    return Store(STATE / "releases")


def _environments() -> Environments:
    return Environments(STATE / "releases")


def _mark(deployment: Deployment) -> None:
    if problem := dashboard.mark(deployment, STATE / "secrets/grafana-admin", dashboard.GRAFANA):
        print(f"bo-release: the dashboards do not show this deployment. {problem}", file=sys.stderr)


def _deployer() -> Deployer:
    return Deployer(STATE / "releases", _store(), _environments(), Lab(REPO), _mark)


def _first(args: argparse.Namespace) -> None:
    environments = _environments()
    for environment in ENVIRONMENTS:
        if environments.current(environment) is None:
            environments.point(environment, _store().fetch(args.version))
            print(f"{environment} starts with {args.version}")


def _deploy(args: argparse.Namespace) -> None:
    built_here = args.release.endswith(".tar.gz")
    package = _store().add(Path(args.release)) if built_here else _store().fetch(args.release)
    print(summary(package.manifest))
    done = _deployer().deploy(args.environment, package)
    print(f"{args.environment} runs {done.release} now, instead of {done.replaces}")


def _rollback(args: argparse.Namespace) -> None:
    done = _deployer().rollback(args.environment, args.release)
    print(f"{args.environment} runs {done.release} again, instead of {done.replaces}")


def _status(_args: argparse.Namespace) -> None:
    environments = _environments()
    for environment in ENVIRONMENTS:
        current = environments.current(environment)
        print(f"{environment:<5} {current.name if current else 'no release yet'}")
    for deployment in environments.deployments()[-10:]:
        print(_line(deployment))


def _line(deployment: Deployment) -> str:
    start = deployment.started_at.astimezone()
    took = ""
    if deployment.finished_at is not None:
        minutes, seconds = divmod(int((deployment.finished_at - deployment.started_at).total_seconds()), 60)
        took = f" after {minutes} min {seconds:02} s"
    problem = f": {deployment.problem}" if deployment.problem else ""
    result = "did not finish" if deployment.result == "running" else deployment.result
    return (
        f"{start:%Y-%m-%d %H:%M}  {deployment.environment:<5} {deployment.action:<9}"
        f"{deployment.replaces} -> {deployment.release}  {result}{took}{problem}"
    )


def _fetch(args: argparse.Namespace) -> None:
    package = _store().fetch(args.version)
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

    command = commands.add_parser("first", help="give each environment without a release this one")
    command.add_argument("version")
    command.set_defaults(run=_first)

    command = commands.add_parser("deploy", help="install a release in an environment")
    command.add_argument("environment", choices=ENVIRONMENTS)
    command.add_argument("release", help="a published version, or the file of a package built here")
    command.set_defaults(run=_deploy)

    command = commands.add_parser("rollback", help="put the release before back")
    command.add_argument("environment", choices=ENVIRONMENTS)
    command.add_argument("release", nargs="?", help="which one that is; needed right after another rollback")
    command.set_defaults(run=_rollback)

    command = commands.add_parser("status", help="what each environment runs, and the last deployments")
    command.set_defaults(run=_status)

    args = parser.parse_args(argv)
    # It warns about every check that uses the root certificates it has, as the second one does.
    logging.getLogger("sigstore").setLevel(logging.ERROR)
    try:
        args.run(args)
    except ReleaseError as e:
        print(f"bo-release: {e}", file=sys.stderr)
        return 1
    return 0

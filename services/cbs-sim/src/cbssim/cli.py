"""`cbs-sim serve` runs the API; `cbs-sim healthcheck` is the container's health command. `cbs-sim dump`
writes the ledger to standard output, and `cbs-sim load` puts one back that it reads there."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from cbssim import transfer
from cbssim.app import create_app
from cbssim.settings import Settings


def _serve(_: argparse.Namespace) -> int:
    try:
        settings = Settings()
    except ValidationError as e:
        problems = "; ".join(
            f"CBS_{'.'.join(map(str, err['loc'])).upper()}: {err['msg']}" for err in e.errors()
        )
        print(f"cbs-sim: invalid configuration: {problems}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(create_app(settings), host="0.0.0.0", port=settings.port, log_config=None)  # noqa: S104
    return 0


def _healthcheck(args: argparse.Namespace) -> int:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/health/live", timeout=3) as response:
            return 0 if response.status == 200 else 1
    except (urllib.error.URLError, TimeoutError):
        return 1


def _dump(_: argparse.Namespace) -> int:
    sys.stdout.buffer.write(transfer.dump(Path(os.environ["CBS_DATABASE"])))
    return 0


def _load(_: argparse.Namespace) -> int:
    try:
        transfer.load(Path(os.environ["CBS_DATABASE"]), sys.stdin.buffer.read())
    except transfer.NotALedgerError as e:
        print(f"cbs-sim: {e}", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cbs-sim", description="Core banking simulator")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="run the API")
    health = commands.add_parser("healthcheck", help="exit 0 when the local liveness endpoint answers 200")
    health.add_argument("--port", type=int, default=8080)
    commands.add_parser("dump", help="write the ledger to standard output")
    commands.add_parser("load", help="replace the ledger with one from standard input")
    args = parser.parse_args(argv)
    return {"serve": _serve, "healthcheck": _healthcheck, "dump": _dump, "load": _load}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

"""`cbs-sim serve` runs the API; `cbs-sim healthcheck` is the container's health command."""

from __future__ import annotations

import argparse
import logging
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence

import uvicorn
from pydantic import ValidationError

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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cbs-sim", description="Core banking simulator")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="run the API")
    health = commands.add_parser("healthcheck", help="exit 0 when the local liveness endpoint answers 200")
    health.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    return {"serve": _serve, "healthcheck": _healthcheck}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

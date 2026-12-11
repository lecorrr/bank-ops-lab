"""Command line: `b2side relay`, `b2side worker`, `b2side check-rules FILE...`, `b2side healthcheck`."""

from __future__ import annotations

import argparse
import asyncio
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import ValidationError

from b2side import app, logs
from b2side.errors import RulesError
from b2side.rules import parse_rule_set
from b2side.settings import Settings


def _settings() -> Settings:
    try:
        return Settings()
    except ValidationError as e:
        problems = "; ".join(
            f"B2_{'.'.join(map(str, err['loc'])).upper()}: {err['msg']}" for err in e.errors()
        )
        raise SystemExit(f"b2side: invalid configuration: {problems}") from None


def _relay(_: argparse.Namespace) -> int:
    settings = _settings()
    logs.configure("b2-relay", settings.environment, app.VERSION)
    asyncio.run(app.run_relay(settings))
    return 0


def _worker(_: argparse.Namespace) -> int:
    settings = _settings()
    logs.configure("b2-worker", settings.environment, app.VERSION)
    asyncio.run(app.run_worker(settings))
    return 0


def _check_rules(args: argparse.Namespace) -> int:
    failed = False
    for path in args.files:
        try:
            rule_set = parse_rule_set(Path(path).read_bytes())
        except (OSError, RulesError) as e:
            print(f"{path}: {e}", file=sys.stderr)
            failed = True
            continue
        summary = (
            f"version {rule_set.version}, {len(rule_set.rules)} rules, default {rule_set.default.action}"
        )
        print(f"{path}: {summary}")
    return 1 if failed else 0


def _healthcheck(args: argparse.Namespace) -> int:
    url = f"http://127.0.0.1:{args.port}/health/live"
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            return 0 if response.status == 200 else 1
    except (urllib.error.URLError, TimeoutError):
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="b2side", description="B2-side processing for Business Online")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("relay", help="publish outbox events to RabbitMQ")
    commands.add_parser("worker", help="decide documents by the rules and post accepted ones")
    check = commands.add_parser("check-rules", help="validate rule set files")
    check.add_argument("files", nargs="+", type=Path)
    health = commands.add_parser("healthcheck", help="exit 0 when the local liveness endpoint answers 200")
    health.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    dispatch: dict[str, Callable[[argparse.Namespace], int]] = {
        "relay": _relay,
        "worker": _worker,
        "check-rules": _check_rules,
        "healthcheck": _healthcheck,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

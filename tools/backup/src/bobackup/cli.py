"""bo-backup: the backups of the lab's Oracle.

    bo-backup run                          back everything up now
    bo-backup try                          restore the backup into a container and compare
    bo-backup list                         how far back it goes, and how the trial restores went
    bo-backup copy "2026-12-24 14:02"      the database as it was then, in a container beside the lab
    bo-backup rows prod document_history   the rows that are missing here, back from that copy
    bo-backup end                          remove the copy
    bo-backup restore                      the whole database back, in the place of this one
    bo-backup export DIRECTORY             an encrypted file to keep somewhere else

The timers use run and try with --older-than HOURS, which do nothing while the last one is younger.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
from datetime import datetime
from pathlib import Path

from bobackup.backups import ENVIRONMENTS, Backups, memory_guard
from bobackup.errors import BackupError
from bobackup.podman import Podman, execute

REPO = Path(__file__).resolve().parents[4]
STATE = Path(os.environ.get("BANKOPS_LAB_STATE", Path.home() / ".local/share/bank-ops-lab"))


def _moment(text: str) -> datetime:
    """A time as the desktop's clock shows it."""
    for form in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, form).astimezone()
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"{text!r} is not a time like '2026-12-24 14:02'")


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="bo-backup", description="The backups of the lab's Oracle.")
    commands = parser.add_subparsers(required=True, metavar="COMMAND", dest="command")
    for name, text in (("run", "back everything up"), ("try", "restore the backup and compare")):
        timed = commands.add_parser(name, help=text)
        timed.add_argument("--older-than", type=int, metavar="HOURS", help="only if the last one is older")
    commands.add_parser("list", help="how far back the backups go, and how the trial restores went")
    copy = commands.add_parser("copy", help="the database as it was at some moment, beside the lab")
    copy.add_argument("moment", type=_moment)
    rows = commands.add_parser("rows", help="rows that are missing here, back from the copy")
    rows.add_argument("environment", choices=sorted(ENVIRONMENTS))
    rows.add_argument("table")
    commands.add_parser("end", help="remove the copy")
    restore = commands.add_parser("restore", help="the whole database back, in the place of this one")
    restore.add_argument("--from", dest="source", type=Path, metavar="FILE", help="what export has written")
    export = commands.add_parser("export", help="an encrypted file to keep somewhere else")
    export.add_argument("directory", type=Path)
    for command in (restore, export):
        command.add_argument("--passphrase-file", type=Path, help="instead of gpg's question")
    restore.add_argument("--yes", action="store_true", help="do not ask")
    return parser.parse_args(argv)


def _run(args: argparse.Namespace, backups: Backups) -> None:
    match args.command:
        case "run":
            backups.run(args.older_than)
        case "try":
            backups.try_it(args.older_than)
        case "list":
            backups.list()
        case "copy":
            backups.copy(args.moment)
        case "rows":
            backups.rows(args.environment, args.table)
        case "end":
            backups.end()
        case "restore":
            _require_consent(args)
            backups.restore(args.source, args.passphrase_file)
        case "export":
            backups.export(args.directory, args.passphrase_file)


def _require_consent(args: argparse.Namespace) -> None:
    if args.yes:
        return
    origin = f"the one in {args.source}" if args.source else "its backup and every log since"
    print(f"This replaces the database of prod and test with {origin}.")
    print(
        "Nothing answers for some minutes. Rows that somebody has removed come back with make copy instead."
    )
    if input("Type restore to go on: ").strip() != "restore":
        raise BackupError("nothing has changed")


def _stop(_signal: int, _frame: object) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None, backups: Backups | None = None) -> int:
    args = _parse(argv)
    # systemd ends a timer's run with it, and the copy has to go first.
    signal.signal(signal.SIGTERM, _stop)
    try:
        _run(args, backups or Backups(Podman(), STATE, memory_guard(execute, REPO)))
    except BackupError as e:
        print(f"bo-backup: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("bo-backup: interrupted", file=sys.stderr)
        return 130
    return 0

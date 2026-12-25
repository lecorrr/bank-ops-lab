"""bo-drill: incidents to practise on.

    bo-drill start                 causes one that has not been resolved yet, and prints its ticket
    bo-drill start uploads-hang    this one
    bo-drill check                 whether the client is served again; if so, the drill is over
    bo-drill end                   puts everything back and says what it was
    bo-drill list                  the incidents, and how the last drill of each went

A drill breaks the real lab: alerts go out, and until it is over that part of the lab does not work.
"""

from __future__ import annotations

import argparse
import sys

from bobackup.podman import Podman
from borelease.errors import ReleaseError

from bodrill import postmortem
from bodrill.broker import Broker
from bodrill.clients import Client, trusting
from bodrill.desktop import Desktop
from bodrill.drills import Drills
from bodrill.edge import Edge
from bodrill.errors import DrillError
from bodrill.history import History
from bodrill.incidents import Access
from bodrill.lab import Lab
from bodrill.monitoring import Monitoring
from bodrill.oracle import Database
from bodrill.records import Records
from bodrill.releases import Releases


def _reach(lab: Lab, name: str) -> Access:
    environment = lab.environment(name)
    desktop = Desktop()
    return Access(
        environment=environment,
        client=Client(
            environment,
            lab.secret(f"{name}-client-{environment.client_code}"),
            trusting(lab.pki / "ca.crt"),
        ),
        database=Database.of(environment.pdb, lab.secret("oracle-sys")),
        broker=Broker(
            lambda arguments: desktop.in_container(environment.rabbit_node, ["rabbitmqctl", *arguments])
        ),
        edge=Edge(environment, lab.pki, desktop),
        desktop=desktop,
        releases=Releases(lab.repo, lab.state),
        history=History(Podman(), environment.pdb),
        directory=lab.state / "drills",
    )


def _drills(lab: Lab) -> Drills:
    postmortems = lab.repo / "docs/postmortems"
    return Drills(
        records=Records(lab.state / "drills", written_up=lambda: postmortem.highest_number(postmortems)),
        reach=lambda name: _reach(lab, name),
        alerts=lambda group, since, until: Monitoring(
            lab.zabbix_api, "grafana", lab.secret("zabbix-grafana")
        ).alerts(group, since, until),
        postmortems=postmortems,
    )


def main(argv: list[str] | None = None, lab: Lab | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bo-drill", description="Incidents to practise on.")
    commands = parser.add_subparsers(required=True, metavar="COMMAND", dest="command")
    start = commands.add_parser("start", help="cause an incident and print its ticket")
    start.add_argument("incident", nargs="?", help="which one (default: one that you have not resolved yet)")
    commands.add_parser("check", help="ask as the client whether it is over")
    commands.add_parser("end", help="put everything back and say what it was")
    commands.add_parser("list", help="the incidents, and how the last drill of each went")
    args = parser.parse_args(argv)

    drills = _drills(lab or Lab())
    try:
        match args.command:
            case "start":
                drills.start(args.incident)
            case "check":
                drills.check()
            case "end":
                drills.end()
            case "list":
                drills.show()
    except (DrillError, ReleaseError) as e:
        print(f"bo-drill: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("bo-drill: interrupted", file=sys.stderr)
        return 130
    return 0

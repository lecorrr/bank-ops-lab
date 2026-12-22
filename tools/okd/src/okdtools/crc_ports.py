#!/usr/bin/python3
"""Keep the ports CRC forwards into the OKD VM on the desktop's loopback.

`crc start` asks CRC's daemon to forward the router's ports from every network interface of the
desktop. This moves each forward that listens beyond loopback to 127.0.0.1 on the same port, so
the cluster answers on this desktop only. It talks to the daemon's API on its Unix socket and
needs nothing but the standard library, as the desktop's own Python runs it.

    okd-ports watch     move them as soon as they appear, for as long as the daemon runs
    okd-ports check     list the forwards; exit 1 if one listens beyond loopback, or if one
                        named with --expect is missing
    okd-ports release   remove the forwards it moved, so the next `crc start` can open its own
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

DAEMON_SOCKET = Path.home() / ".crc" / "sockets" / "crc-http.sock"
FORWARDER_API = "/network/services/forwarder"
DAEMON_TIMEOUT_S = 10.0
WATCH_INTERVAL_S = 2.0
# How often the watcher asks the daemon although no TCP listener has changed.
FULL_LOOK_S = 300.0

PROC_NET = Path("/proc/self/net")
TCP_LISTEN = "0A"  # the state column of /proc/net/tcp

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
NETWORK_PROTOCOLS = frozenset({"tcp", "udp"})
# The VM's address on CRC's virtual network, and the router ports CRC forwards to it.
VM_ADDRESS = "192.168.127.2"
ROUTER_PORTS = frozenset({"80", "443"})

# Priorities that the journal reads from a "<N>" prefix on a service's own lines.
NOTICE, ERROR = 5, 3

Log = Callable[[int, str], None]
Listeners = Callable[[], frozenset[tuple[str, str]]]


class DaemonError(Exception):
    """CRC's daemon could not be reached, refused a request or answered nonsense."""


@dataclass(frozen=True)
class Forward:
    """One forward of CRC's daemon: a listener on the desktop and its target in the VM."""

    protocol: str
    local: str
    remote: str

    @property
    def host(self) -> str:
        """The listening address, empty for a listener on every interface (':443')."""
        return self.local.rpartition(":")[0].strip("[]")

    @property
    def port(self) -> str:
        return self.local.rpartition(":")[2]

    def beyond_loopback(self) -> bool:
        return self.protocol in NETWORK_PROTOCOLS and self.host not in LOOPBACK_HOSTS

    def on_loopback(self) -> Forward:
        return Forward(self.protocol, f"127.0.0.1:{self.port}", self.remote)

    def moved_router_port(self) -> bool:
        """True for a router port on loopback, which is what `watch` leaves behind."""
        remote_host, _, remote_port = self.remote.rpartition(":")
        return (
            self.protocol == "tcp"
            and not self.beyond_loopback()
            and remote_host == VM_ADDRESS
            and remote_port in ROUTER_PORTS
        )


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: Path, timeout_s: float) -> None:
        super().__init__("localhost", timeout=timeout_s)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(os.fspath(self._socket_path))
        except OSError:
            sock.close()
            raise
        self.sock = sock


class Daemon:
    """The forwarder API of CRC's daemon, which belongs to gvisor-tap-vsock."""

    def __init__(self, socket_path: Path = DAEMON_SOCKET, timeout_s: float = DAEMON_TIMEOUT_S) -> None:
        self._socket_path = socket_path
        self._timeout_s = timeout_s

    def _call(self, method: str, path: str, body: dict[str, str] | None = None) -> bytes:
        connection = _UnixHTTPConnection(self._socket_path, self._timeout_s)
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            connection.request(method, FORWARDER_API + path, body=payload, headers=headers)
            response = connection.getresponse()
            data = response.read()
        except (OSError, http.client.HTTPException) as e:
            raise DaemonError(f"cannot reach CRC's daemon at {self._socket_path}: {e}") from e
        finally:
            connection.close()
        if response.status != http.HTTPStatus.OK:
            text = data.decode(errors="replace").strip()
            raise DaemonError(f"{method} {path} answered {response.status}: {text}")
        return data

    def forwards(self) -> list[Forward]:
        try:
            rows = json.loads(self._call("GET", "/all"))
            return [Forward(str(row["protocol"]), str(row["local"]), str(row["remote"])) for row in rows]
        except (ValueError, TypeError, KeyError) as e:
            raise DaemonError(f"CRC's daemon listed its forwards in an unknown form: {e}") from e

    def expose(self, forward: Forward) -> None:
        self._call(
            "POST",
            "/expose",
            {"protocol": forward.protocol, "local": forward.local, "remote": forward.remote},
        )

    def unexpose(self, forward: Forward) -> None:
        self._call("POST", "/unexpose", {"protocol": forward.protocol, "local": forward.local})


def move_to_loopback(daemon: Daemon) -> list[str]:
    """Move every forward that listens beyond loopback to 127.0.0.1; return what changed.

    The wildcard listener goes first: while it holds the port, 127.0.0.1 cannot bind it.
    """
    forwards = daemon.forwards()
    taken = {(forward.protocol, forward.local) for forward in forwards}
    changes = []
    for forward in forwards:
        if not forward.beyond_loopback():
            continue
        daemon.unexpose(forward)
        moved = forward.on_loopback()
        if (moved.protocol, moved.local) in taken:
            changes.append(f"closed {forward.local}; {moved.local} is forwarded already")
            continue
        daemon.expose(moved)
        taken.add((moved.protocol, moved.local))
        changes.append(f"moved {forward.local} to {moved.local}, forwarding to {forward.remote}")
    return changes


def release(daemon: Daemon) -> list[str]:
    """Remove the router ports moved to loopback.

    `crc stop` removes every forward, but a VM that stopped any other way leaves them, and then
    `crc start` fails to open the router's port on every interface, as 127.0.0.1 still holds it.
    """
    changes = []
    for forward in daemon.forwards():
        if forward.moved_router_port():
            daemon.unexpose(forward)
            changes.append(f"removed {forward.local}, which forwarded to {forward.remote}")
    return changes


def tcp_listeners(net: Path = PROC_NET) -> frozenset[tuple[str, str]]:
    """The desktop's listening TCP sockets as the kernel lists them: address and inode."""
    found = set()
    for table in ("tcp", "tcp6"):
        try:
            rows = (net / table).read_text().splitlines()[1:]
        except FileNotFoundError:
            continue  # no IPv6
        for row in rows:
            fields = row.split()
            if fields[3] == TCP_LISTEN:
                found.add((fields[1], fields[9]))
    return frozenset(found)


def watch(
    daemon: Daemon,
    log: Log,
    listeners: Listeners = tcp_listeners,
    sleep: Callable[[float], None] = time.sleep,
) -> NoReturn:
    """Move forwards to loopback within a couple of seconds; report each error once.

    CRC's daemon logs every request, so it is asked only when a TCP listener has come or gone on
    the desktop, and every few minutes for anything else, such as a UDP forward.
    """
    last_error = ""
    seen: frozenset[tuple[str, str]] | None = None
    since_asked_s = 0.0
    while True:
        current = listeners()
        if current != seen or since_asked_s >= FULL_LOOK_S:
            try:
                for change in move_to_loopback(daemon):
                    log(NOTICE, change)
            except DaemonError as e:
                # These listeners do not count as seen, so the next look asks again.
                if str(e) != last_error:
                    log(ERROR, str(e))
                    last_error = str(e)
            else:
                seen, since_asked_s, last_error = current, 0.0, ""
        sleep(WATCH_INTERVAL_S)
        since_asked_s += WATCH_INTERVAL_S


def check(daemon: Daemon, expected: list[str], out: Callable[[str], None]) -> int:
    forwards = sorted(daemon.forwards(), key=lambda forward: (forward.protocol, forward.local))
    for forward in forwards:
        flag = "   beyond loopback" if forward.beyond_loopback() else ""
        out(f"{forward.protocol:5} {forward.local:30} -> {forward.remote}{flag}")
    present = {forward.local for forward in forwards}
    problems = [
        f"{forward.local} listens beyond loopback" for forward in forwards if forward.beyond_loopback()
    ]
    problems += [f"{local} is not forwarded" for local in expected if local not in present]
    for problem in problems:
        out(f"FAIL: {problem}")
    if not problems:
        out("PASS: every forward listens on loopback only")
    return 1 if problems else 0


def journal_log(priority: int, message: str) -> None:
    """Write to stderr, with the priority prefix the journal reads when systemd runs us."""
    prefix = f"<{priority}>" if os.environ.get("JOURNAL_STREAM") else ""
    print(f"{prefix}{message}", file=sys.stderr, flush=True)


def listen_address(text: str) -> str:
    host, _, port = text.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise argparse.ArgumentTypeError(f"expected ADDRESS:PORT, such as 127.0.0.1:443, not {text!r}")
    return text


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="okd-ports", description=__doc__.splitlines()[0])
    parser.add_argument("--socket", type=Path, default=DAEMON_SOCKET, help="the daemon's HTTP socket")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("watch", help="move forwards to loopback for as long as the daemon runs")
    check_parser = commands.add_parser("check", help="list the forwards and judge them")
    check_parser.add_argument(
        "--expect",
        type=listen_address,
        action="append",
        default=[],
        metavar="ADDRESS:PORT",
        help="a forward that must exist, such as 127.0.0.1:443; may repeat",
    )
    commands.add_parser("release", help="remove the router ports moved to loopback")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    daemon = Daemon(args.socket)
    try:
        if args.command == "watch":
            watch(daemon, journal_log)
        if args.command == "check":
            return check(daemon, args.expect, print)
        for change in release(daemon):
            print(change)
    except DaemonError as e:
        print(f"okd-ports: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

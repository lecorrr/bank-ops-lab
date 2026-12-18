"""okd-ports against a fake CRC daemon that serves the forwarder API on a real Unix socket."""

from __future__ import annotations

import http.server
import json
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from okdtools import crc_ports
from okdtools.crc_ports import Daemon, DaemonError, Forward

SSH = Forward("tcp", "127.0.0.1:2222", "192.168.127.2:22")
API = Forward("tcp", "127.0.0.1:6443", "192.168.127.2:6443")
PODMAN = Forward(
    "unix", "/home/lecor/.crc/crc-podman.sock", "ssh-tunnel://core@192.168.127.2:22/run/podman/podman.sock"
)
HTTPS_EVERYWHERE = Forward("tcp", ":443", "192.168.127.2:443")
HTTP_EVERYWHERE = Forward("tcp", ":18480", "192.168.127.2:80")


class FakeForwarder:
    """The daemon's state, refusing what Linux and gvisor-tap-vsock refuse."""

    def __init__(self, forwards: list[Forward]) -> None:
        self.forwards = {(f.protocol, f.local): f for f in forwards}
        self.down = False
        self.broken_listing = False

    def expose(self, forward: Forward) -> str:
        if (forward.protocol, forward.local) in self.forwards:
            return "proxy already running"
        if forward.protocol == "tcp":
            for other in self.forwards.values():
                same_port = other.protocol == "tcp" and other.port == forward.port
                if same_port and (not other.host or not forward.host):
                    return f"listen tcp {forward.local}: bind: address already in use"
        self.forwards[(forward.protocol, forward.local)] = forward
        return ""

    def unexpose(self, protocol: str, local: str) -> str:
        if self.forwards.pop((protocol, local), None) is None:
            return "proxy not found"
        return ""


def make_handler(state: FakeForwarder) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def reply(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path != "/network/services/forwarder/all":
                self.reply(404, b"404 page not found")
            elif state.broken_listing:
                self.reply(200, b"{not json")
            else:
                rows = [vars(f) for f in state.forwards.values()]
                self.reply(200, json.dumps(rows).encode())

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/network/services/forwarder/expose":
                error = state.expose(Forward(body["protocol"], body["local"], body["remote"]))
            elif self.path == "/network/services/forwarder/unexpose":
                error = state.unexpose(body["protocol"], body["local"])
            else:
                self.reply(404, b"404 page not found")
                return
            self.reply(500 if error else 200, error.encode() + b"\n")

    return Handler


@pytest.fixture
def daemon(tmp_path: Path) -> Iterator[tuple[Daemon, FakeForwarder]]:
    state = FakeForwarder([SSH, API, PODMAN, HTTPS_EVERYWHERE, HTTP_EVERYWHERE])
    path = tmp_path / "crc-http.sock"
    server = socketserver.UnixStreamServer(str(path), make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Daemon(path, timeout_s=5), state
    server.shutdown()
    server.server_close()


def locals_of(state: FakeForwarder) -> set[str]:
    return {local for _, local in state.forwards}


def test_forwards_beyond_loopback_move_to_loopback_once(daemon: tuple[Daemon, FakeForwarder]) -> None:
    client, state = daemon

    changes = crc_ports.move_to_loopback(client)

    assert changes == [
        "moved :443 to 127.0.0.1:443, forwarding to 192.168.127.2:443",
        "moved :18480 to 127.0.0.1:18480, forwarding to 192.168.127.2:80",
    ]
    assert locals_of(state) == {SSH.local, API.local, PODMAN.local, "127.0.0.1:443", "127.0.0.1:18480"}
    assert state.forwards[("tcp", "127.0.0.1:443")].remote == "192.168.127.2:443"
    assert crc_ports.move_to_loopback(client) == []


def test_a_port_already_on_loopback_only_closes_the_wildcard(daemon: tuple[Daemon, FakeForwarder]) -> None:
    client, state = daemon
    del state.forwards[("tcp", ":443")]
    state.forwards[("tcp", "127.0.0.1:443")] = HTTPS_EVERYWHERE.on_loopback()
    state.forwards[("tcp", "0.0.0.0:443")] = Forward("tcp", "0.0.0.0:443", "192.168.127.2:443")

    changes = crc_ports.move_to_loopback(client)

    assert "closed 0.0.0.0:443; 127.0.0.1:443 is forwarded already" in changes
    assert not any(forward.beyond_loopback() for forward in client.forwards())


@pytest.mark.parametrize(
    ("local", "beyond"),
    [
        (":443", True),
        ("0.0.0.0:443", True),
        ("[::]:443", True),
        ("192.168.0.20:443", True),
        ("127.0.0.1:443", False),
        ("[::1]:443", False),
        ("localhost:443", False),
    ],
)
def test_only_loopback_addresses_count_as_loopback(local: str, beyond: bool) -> None:
    assert Forward("tcp", local, "192.168.127.2:443").beyond_loopback() is beyond


def test_unix_sockets_are_not_network_listeners() -> None:
    assert not PODMAN.beyond_loopback()


def test_release_removes_the_moved_router_ports_only(daemon: tuple[Daemon, FakeForwarder]) -> None:
    client, state = daemon
    crc_ports.move_to_loopback(client)

    changes = crc_ports.release(client)

    assert len(changes) == 2
    assert locals_of(state) == {SSH.local, API.local, PODMAN.local}
    assert crc_ports.release(client) == []


def test_after_release_crc_can_open_its_wildcard_again(daemon: tuple[Daemon, FakeForwarder]) -> None:
    client, state = daemon
    crc_ports.move_to_loopback(client)
    assert state.expose(HTTPS_EVERYWHERE).endswith("address already in use")

    crc_ports.release(client)

    assert state.expose(HTTPS_EVERYWHERE) == ""


def test_check_judges_the_forwards(daemon: tuple[Daemon, FakeForwarder]) -> None:
    client, _ = daemon
    lines: list[str] = []

    assert crc_ports.check(client, ["127.0.0.1:443"], lines.append) == 1
    assert "FAIL: :443 listens beyond loopback" in lines
    assert "FAIL: 127.0.0.1:443 is not forwarded" in lines

    crc_ports.move_to_loopback(client)
    lines.clear()
    assert crc_ports.check(client, ["127.0.0.1:443"], lines.append) == 0
    assert lines[-1] == "PASS: every forward listens on loopback only"
    assert any(line.startswith("tcp   127.0.0.1:443") for line in lines)


def test_the_watcher_logs_each_change_and_each_error_once(
    daemon: tuple[Daemon, FakeForwarder], tmp_path: Path
) -> None:
    client, state = daemon
    logged: list[tuple[int, str]] = []

    def crc_starts_again() -> None:
        state.forwards.pop(("tcp", "127.0.0.1:443"))
        state.forwards[("tcp", ":443")] = HTTPS_EVERYWHERE

    rounds = iter([lambda: None, crc_starts_again])

    class Stop(Exception):
        pass

    def sleep(_: float) -> None:
        action = next(rounds, None)
        if action is None:
            raise Stop
        action()

    with pytest.raises(Stop):
        crc_ports.watch(client, lambda priority, message: logged.append((priority, message)), sleep)
    assert [priority for priority, _ in logged] == [crc_ports.NOTICE] * 3
    assert logged[-1][1] == "moved :443 to 127.0.0.1:443, forwarding to 192.168.127.2:443"

    gone = Daemon(tmp_path / "no-such.sock", timeout_s=1)
    logged.clear()
    rounds = iter([lambda: None, lambda: None])
    with pytest.raises(Stop):
        crc_ports.watch(gone, lambda priority, message: logged.append((priority, message)), sleep)
    assert len(logged) == 1
    assert logged[0][0] == crc_ports.ERROR
    assert "cannot reach CRC's daemon" in logged[0][1]


def test_the_daemons_refusals_and_nonsense_are_errors(daemon: tuple[Daemon, FakeForwarder]) -> None:
    client, state = daemon
    with pytest.raises(DaemonError, match="answered 500: proxy already running"):
        client.expose(SSH)
    with pytest.raises(DaemonError, match="answered 500: proxy not found"):
        client.unexpose(Forward("tcp", "127.0.0.1:9", "192.168.127.2:9"))
    state.broken_listing = True
    with pytest.raises(DaemonError, match="unknown form"):
        client.forwards()


def test_main_checks_and_releases(
    daemon: tuple[Daemon, FakeForwarder], capsys: pytest.CaptureFixture[str]
) -> None:
    client, _ = daemon
    socket = str(client._socket_path)

    assert crc_ports.main(["--socket", socket, "check"]) == 1
    crc_ports.move_to_loopback(client)
    assert crc_ports.main(["--socket", socket, "check", "--expect", "127.0.0.1:443"]) == 0
    assert crc_ports.main(["--socket", socket, "release"]) == 0
    assert "removed 127.0.0.1:443, which forwarded to 192.168.127.2:443" in capsys.readouterr().out


def test_main_reports_an_unreachable_daemon(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert crc_ports.main(["--socket", str(tmp_path / "missing.sock"), "check"]) == 2
    assert capsys.readouterr().err.startswith("okd-ports: cannot reach CRC's daemon")


@pytest.mark.parametrize("bad", ["443", "127.0.0.1:", "127.0.0.1:http", ":443", "127.0.0.1:70000"])
def test_main_refuses_a_malformed_expectation(bad: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        crc_ports.main(["check", "--expect", bad])
    assert stopped.value.code == 2
    assert "expected ADDRESS:PORT" in capsys.readouterr().err


def test_journal_lines_carry_their_priority_under_systemd(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    crc_ports.journal_log(crc_ports.NOTICE, "moved")
    monkeypatch.setenv("JOURNAL_STREAM", "8:12345")
    crc_ports.journal_log(crc_ports.ERROR, "failed")
    assert capsys.readouterr().err == "moved\n<3>failed\n"

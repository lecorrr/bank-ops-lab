from __future__ import annotations

import base64
import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from borelease.dashboard import mark
from borelease.environments import Deployment

DEPLOYMENT = Deployment(
    number=7,
    environment="test",
    action="deploy",
    release="0.2.0",
    package="ab" * 32,
    replaces="0.1.0",
    started_at=datetime(2026, 12, 28, 12, 0, tzinfo=UTC),
    finished_at=datetime(2026, 12, 28, 12, 4, tzinfo=UTC),
    result="passed",
)


class _Grafana(BaseHTTPRequestHandler):
    status = 200
    received: list[tuple[str, str, dict[str, object]]] = []  # noqa: RUF012 (emptied by the fixture)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.received.append((self.path, self.headers["Authorization"], body))
        self.send_response(self.status)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def grafana(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    _Grafana.received.clear()
    _Grafana.status = 200
    with HTTPServer(("127.0.0.1", 0), _Grafana) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{http.server_port}/grafana"
        http.shutdown()
        thread.join()


@pytest.fixture
def password(tmp_path: Path) -> Path:
    path = tmp_path / "grafana-admin"
    path.write_text("secret\n")
    return path


def test_a_deployment_is_drawn_from_its_start_to_its_end(grafana: str, password: Path) -> None:
    assert mark(DEPLOYMENT, password, grafana) is None

    ((path, login, body),) = _Grafana.received
    assert path == "/grafana/api/annotations"
    assert base64.b64decode(login.removeprefix("Basic ")) == b"admin:secret"
    assert body == {
        "time": 1798459200000,
        "timeEnd": 1798459440000,
        "tags": ["deployment", "test", "deploy", "passed"],
        "text": "deploy 0.1.0 -> 0.2.0: passed",
    }


def test_a_grafana_that_refuses_or_is_off_is_only_a_note(
    grafana: str, password: Path, tmp_path: Path
) -> None:
    _Grafana.status = 401
    assert mark(DEPLOYMENT, password, grafana) == "Grafana answers 401"
    assert str(mark(DEPLOYMENT, password, "http://127.0.0.1:1")).startswith("Grafana cannot be asked: ")
    assert "No such file" in str(mark(DEPLOYMENT, tmp_path / "missing", grafana))

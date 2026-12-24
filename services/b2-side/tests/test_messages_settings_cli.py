from __future__ import annotations

import pytest

from b2side import cli, messages
from b2side.contracts import EventType, OutboxEvent
from b2side.errors import MessageError
from b2side.settings import Settings
from tests.conftest import REPO_ROOT

ENV = {
    "B2_ENVIRONMENT": "test",
    "B2_DB_DSN": "oracle:1521/BOTEST",
    "B2_DB_USER": "bo_b2",
    "B2_DB_PASSWORD": "secret",
    "B2_AMQP_URLS": "amqp://b2:secret@rabbit-test:5672/bo",
    "B2_CONSUL_URL": "http://consul-test:8500",
    "B2_CONSUL_TOKEN": "token",
    "B2_RULES_KEY": "bankops/test/b2/rules",
    "B2_CBS_URL": "http://cbs-sim-test:8080",
}


def test_an_event_survives_a_round_trip() -> None:
    event = OutboxEvent(id=5, document_id=77, event_type=EventType.ACCEPTED)

    decoded = messages.decode(messages.encode(event, "prod"))

    assert (decoded.event_id, decoded.document_id, decoded.event_type, decoded.environment) == (
        5,
        77,
        EventType.ACCEPTED,
        "prod",
    )


def test_fields_that_a_newer_sender_adds_are_named_and_passed_over() -> None:
    known = b'"event_id":1,"event_type":"document.submitted","document_id":2,"environment":"test"'

    assert messages.decode(b"{" + known + b"}").unknown_fields == []
    newer = messages.decode(b"{" + known + b',"trace":{"id":7},"priority":"HIGH"}')
    assert newer.document_id == 2
    assert newer.unknown_fields == ["priority", "trace"]


def test_a_message_without_what_the_worker_needs_is_refused() -> None:
    with pytest.raises(MessageError, match="document_id: Field required"):
        messages.decode(b'{"event_id":1,"event_type":"document.submitted","environment":"test"}')


def test_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("B2_AMQP_URLS", "amqp://b2:x@rabbit1:5672/bo, amqp://b2:x@rabbit2:5672/bo")

    settings = Settings()

    assert settings.amqp_url_list() == ["amqp://b2:x@rabbit1:5672/bo", "amqp://b2:x@rabbit2:5672/bo"]
    assert settings.db_schema == "BO_OWNER"
    assert "secret" not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("B2_AMQP_URLS", "http://rabbit1:15672"),
        ("B2_AMQP_URLS", " , "),
        ("B2_DB_DSN", "oracle/BOTEST"),
        ("B2_ENVIRONMENT", "staging"),
        ("B2_DB_SCHEMA", "bo_owner; DROP TABLE documents"),
    ],
)
def test_invalid_settings_stop_startup_naming_the_variable(
    name: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, setting in ENV.items():
        monkeypatch.setenv(key, setting)
    monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit, match=name):
        cli._settings()


def test_check_rules_accepts_the_repository_rule_sets(capsys: pytest.CaptureFixture[str]) -> None:
    paths = [str(REPO_ROOT / "config" / "rules" / name) for name in ("prod.json", "test.json")]

    assert cli.main(["check-rules", *paths]) == 0
    assert "version 2026-12-11.1" in capsys.readouterr().out


def test_check_rules_fails_on_an_invalid_file(tmp_path: object, capsys: pytest.CaptureFixture[str]) -> None:
    broken = REPO_ROOT / "services" / "b2-side" / "pyproject.toml"

    assert cli.main(["check-rules", str(broken)]) == 1
    assert "invalid rule set" in capsys.readouterr().err


def test_healthcheck_fails_when_nothing_listens() -> None:
    assert cli.main(["healthcheck", "--port", "9"]) == 1

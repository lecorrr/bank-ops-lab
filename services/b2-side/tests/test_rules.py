from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from b2side.contracts import Action
from b2side.errors import RulesError
from b2side.rules import DEFAULT_RULE_ID, evaluate, parse_rule_set
from tests.conftest import BLOCKED_PAYEE, NOON_KYIV, PAYEE, REPO_ROOT, make_document

BASE = {
    "version": "t1",
    "default": {"action": "MANUAL", "reason": "nothing matched"},
    "rules": [
        {
            "id": "blocked",
            "action": "REJECT",
            "reason": "blocked",
            "when": {"payee_iban_in": [BLOCKED_PAYEE]},
        },
        {"id": "large", "action": "MANUAL", "reason": "large", "when": {"amount_over": "100000.00"}},
        {
            "id": "night",
            "action": "MANUAL",
            "reason": "night",
            "when": {"outside_hours": {"start": "08:00", "end": "20:00", "timezone": "Europe/Kyiv"}},
        },
        {"id": "routine", "action": "ACCEPT", "reason": "routine", "when": {"amount_at_most": "100000.00"}},
    ],
}


def rule_set(**changes: object) -> bytes:
    return json.dumps({**BASE, **changes}).encode()


@pytest.mark.parametrize("environment", ["prod", "test"])
def test_the_rule_sets_in_the_repository_are_valid(environment: str) -> None:
    rules = parse_rule_set((REPO_ROOT / "config" / "rules" / f"{environment}.json").read_bytes())

    assert rules.default.action is Action.MANUAL
    assert rules.rules[0].id == "blocked-payees"


@pytest.mark.parametrize(
    ("document", "now", "expected"),
    [
        (make_document(amount_minor=50_000), NOON_KYIV, ("routine", Action.ACCEPT)),
        (make_document(amount_minor=10_000_000), NOON_KYIV, ("routine", Action.ACCEPT)),
        (make_document(amount_minor=10_000_001), NOON_KYIV, ("large", Action.MANUAL)),
        (make_document(amount_minor=100, payee_iban=BLOCKED_PAYEE), NOON_KYIV, ("blocked", Action.REJECT)),
        (make_document(amount_minor=100), datetime(2026, 12, 9, 18, 0, tzinfo=UTC), ("night", Action.MANUAL)),
        (
            make_document(amount_minor=100),
            datetime(2026, 12, 9, 6, 0, tzinfo=UTC),
            ("routine", Action.ACCEPT),
        ),
    ],
    ids=["small", "exactly-the-limit", "one-kopiyka-over", "blocked-first", "20:00-kyiv", "08:00-kyiv"],
)
def test_the_first_matching_rule_decides(
    document: object, now: datetime, expected: tuple[str, Action]
) -> None:
    decision = evaluate(parse_rule_set(rule_set()), document, now)  # type: ignore[arg-type]

    assert (decision.rule_id, decision.action) == expected


def test_the_default_decides_when_no_rule_matches() -> None:
    rules = parse_rule_set(rule_set(rules=[BASE["rules"][0]]))  # type: ignore[index]

    decision = evaluate(rules, make_document(), NOON_KYIV)

    assert (decision.rule_id, decision.action, decision.reason) == (
        DEFAULT_RULE_ID,
        Action.MANUAL,
        "nothing matched",
    )


def test_purpose_keywords_match_without_regard_to_case() -> None:
    rules = parse_rule_set(
        rule_set(
            rules=[
                {
                    "id": "loans",
                    "action": "MANUAL",
                    "reason": "loan",
                    "when": {"purpose_contains_any": ["ПОЗИК"]},
                }
            ]
        )
    )

    assert evaluate(rules, make_document(purpose="Повернення позики"), NOON_KYIV).rule_id == "loans"
    assert evaluate(rules, make_document(purpose="Оплата за зерно"), NOON_KYIV).rule_id == DEFAULT_RULE_ID


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"surprise": 1}, "Extra inputs are not permitted"),
        ({"version": "has spaces"}, "version: String should match pattern"),
        ({"rules": [{"id": "x", "action": "ACCEPT", "reason": "r", "when": {}}]}, "at least one condition"),
        (
            {"rules": [{"id": "x", "action": "ACCEPT", "reason": "r", "when": {"amount_over": 5.5}}]},
            "strings",
        ),
        (
            {"rules": [{"id": "x", "action": "ACCEPT", "reason": "r", "when": {"amount_over": "1.001"}}]},
            "decimal",
        ),
        (
            {"rules": [{"id": "x", "action": "ACCEPT", "reason": "r", "when": {"amount_over": "0"}}]},
            "greater than 0",
        ),
        ({"rules": [{"id": "x", "action": "MAYBE", "reason": "r", "when": {"amount_over": "1"}}]}, "action"),
        (
            {"rules": [{"id": "x", "action": "ACCEPT", "reason": "r", "when": {"payee_iban_in": []}}]},
            "at least 1",
        ),
        (
            {"rules": [{"id": "x", "action": "ACCEPT", "reason": "r", "when": {"payee_iban_in": ["DE1"]}}]},
            "pattern",
        ),
        (
            {
                "rules": [
                    {
                        "id": "x",
                        "action": "ACCEPT",
                        "reason": "r",
                        "when": {"amount_over": "2", "amount_at_most": "1"},
                    }
                ]
            },
            "can never match",
        ),
        (
            {
                "rules": [
                    {
                        "id": "x",
                        "action": "ACCEPT",
                        "reason": "r",
                        "when": {
                            "outside_hours": {"start": "20:00", "end": "08:00", "timezone": "Europe/Kyiv"}
                        },
                    }
                ]
            },
            "start must be earlier than end",
        ),
        (
            {
                "rules": [
                    {
                        "id": "x",
                        "action": "ACCEPT",
                        "reason": "r",
                        "when": {
                            "outside_hours": {"start": "08:00", "end": "20:00", "timezone": "Mars/Base"}
                        },
                    }
                ]
            },
            "unknown time zone",
        ),
        ({"rules": [BASE["rules"][0], BASE["rules"][0]]}, "repeated: blocked"),  # type: ignore[index]
        (
            {"rules": [{"id": "default", "action": "ACCEPT", "reason": "r", "when": {"amount_over": "1"}}]},
            "reserved",
        ),
    ],
    ids=[
        "unknown-key",
        "bad-version",
        "no-condition",
        "float-amount",
        "three-decimals",
        "zero-amount",
        "unknown-action",
        "empty-list",
        "foreign-iban",
        "impossible-range",
        "hours-wrap",
        "unknown-zone",
        "duplicate-id",
        "reserved-id",
    ],
)
def test_an_invalid_rule_set_is_refused_with_the_reason(changes: dict[str, object], message: str) -> None:
    with pytest.raises(RulesError, match=message):
        parse_rule_set(rule_set(**changes))


def test_garbage_is_refused() -> None:
    with pytest.raises(RulesError, match="invalid rule set"):
        parse_rule_set(b"{not json")


@given(
    amount_minor=st.integers(min_value=1, max_value=999_999_999_999_999),
    minutes=st.integers(min_value=0, max_value=7 * 24 * 60),
)
def test_every_document_gets_exactly_the_decision_of_one_rule_or_the_default(
    amount_minor: int, minutes: int
) -> None:
    rules = parse_rule_set(rule_set())
    now = NOON_KYIV + timedelta(minutes=minutes)

    decision = evaluate(rules, make_document(amount_minor=amount_minor), now)

    if amount_minor > 10_000_000:
        assert decision.rule_id == "large"
    elif not 6 <= now.hour < 18:
        assert decision.rule_id == "night"
    else:
        assert decision.rule_id == "routine"
    assert decision.reason == decision.rule_id


@given(amount_minor=st.integers(min_value=1, max_value=999_999_999_999_999))
def test_the_limit_rules_split_amounts_without_a_gap(amount_minor: int) -> None:
    rules = parse_rule_set(
        rule_set(
            rules=[
                {"id": "large", "action": "MANUAL", "reason": "large", "when": {"amount_over": "1000.00"}},
                {"id": "small", "action": "ACCEPT", "reason": "small", "when": {"amount_at_most": "1000.00"}},
            ]
        )
    )

    decision = evaluate(rules, make_document(amount_minor=amount_minor, payee_iban=PAYEE), NOON_KYIV)

    assert decision.rule_id == ("large" if amount_minor > 100_000 else "small")

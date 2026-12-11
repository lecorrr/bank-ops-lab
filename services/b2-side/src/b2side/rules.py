"""The B2 auto-processing rules: which uploaded documents are accepted automatically, which wait
for an operator in the back office and which are refused.

A rule set is JSON, kept in git (config/rules/<env>.json) and published to Consul KV. Rules are
tried in order and the first rule whose conditions all hold decides; when none holds, the
default decides. Amounts are hryvnia given as strings with at most two decimals, compared in
kopiykas, so no float ever touches money.
"""

from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal
from typing import Annotated, Any, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from b2side.contracts import Action, Decision, Document
from b2side.errors import RulesError

DEFAULT_RULE_ID = "default"


def _refuse_float(value: Any) -> Any:
    if isinstance(value, float):
        raise ValueError('write amounts as strings, e.g. "100000.00"; JSON numbers lose kopiykas')
    return value


Hryvnia = Annotated[Decimal, BeforeValidator(_refuse_float), Field(gt=0, max_digits=15, decimal_places=2)]
Iban = Annotated[str, Field(pattern=r"^UA\d{27}$")]
TaxId = Annotated[str, Field(pattern=r"^(\d{8}|\d{10})$")]
Ibans = Annotated[frozenset[Iban], Field(min_length=1)]
TaxIds = Annotated[frozenset[TaxId], Field(min_length=1)]
Words = Annotated[tuple[Annotated[str, Field(min_length=2, max_length=60)], ...], Field(min_length=1)]


def _kopiykas(amount: Decimal) -> int:
    return int(amount * 100)


class Hours(BaseModel):
    """Business hours in a time zone: from start (inclusive) to end (exclusive), same day."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start: time
    end: time
    timezone: str

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"unknown time zone {value!r}") from e
        return value

    @model_validator(mode="after")
    def _start_before_end(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be earlier than end")
        return self

    def contains(self, moment: datetime) -> bool:
        local = moment.astimezone(ZoneInfo(self.timezone)).time()
        return self.start <= local < self.end


class Conditions(BaseModel):
    """Every condition that is set must hold for the rule to match."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    amount_over: Hryvnia | None = None
    amount_at_most: Hryvnia | None = None
    payee_iban_in: Ibans | None = None
    payer_iban_in: Ibans | None = None
    payee_tax_id_in: TaxIds | None = None
    purpose_contains_any: Words | None = None
    outside_hours: Hours | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> Self:
        if all(getattr(self, name) is None for name in type(self).model_fields):
            raise ValueError("a rule needs at least one condition")
        if (
            self.amount_over is not None
            and self.amount_at_most is not None
            and self.amount_over >= self.amount_at_most
        ):
            raise ValueError("amount_over must be below amount_at_most, or the rule can never match")
        return self

    def matches(self, document: Document, now: datetime) -> bool:
        checks = (
            self.amount_over is None or document.amount_minor > _kopiykas(self.amount_over),
            self.amount_at_most is None or document.amount_minor <= _kopiykas(self.amount_at_most),
            self.payee_iban_in is None or document.payee_iban in self.payee_iban_in,
            self.payer_iban_in is None or document.payer_iban in self.payer_iban_in,
            self.payee_tax_id_in is None or document.payee_tax_id in self.payee_tax_id_in,
            self.purpose_contains_any is None
            or any(word.casefold() in document.purpose.casefold() for word in self.purpose_contains_any),
            self.outside_hours is None or not self.outside_hours.contains(now),
        )
        return all(checks)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    action: Action
    reason: str = Field(min_length=1, max_length=160)
    when: Conditions


class Fallback(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Action
    reason: str = Field(min_length=1, max_length=160)


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(pattern=r"^[A-Za-z0-9._-]{1,40}$")
    default: Fallback
    rules: tuple[Rule, ...]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [rule.id for rule in self.rules]
        if DEFAULT_RULE_ID in ids:
            raise ValueError(f"{DEFAULT_RULE_ID!r} is reserved for the fallback decision")
        duplicates = sorted({rule_id for rule_id in ids if ids.count(rule_id) > 1})
        if duplicates:
            raise ValueError(f"rule ids must be unique, repeated: {', '.join(duplicates)}")
        return self


def parse_rule_set(raw: bytes | str) -> RuleSet:
    try:
        return RuleSet.model_validate_json(raw)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(map(str, err['loc'])) or 'document'}: {err['msg']}" for err in e.errors()
        )
        raise RulesError(f"invalid rule set: {problems}") from e


def evaluate(rule_set: RuleSet, document: Document, now: datetime) -> Decision:
    """The decision of the first rule that matches, or the fallback."""
    for rule in rule_set.rules:
        if rule.when.matches(document, now):
            return Decision(action=rule.action, rule_id=rule.id, reason=rule.reason)
    return Decision(action=rule_set.default.action, rule_id=DEFAULT_RULE_ID, reason=rule_set.default.reason)

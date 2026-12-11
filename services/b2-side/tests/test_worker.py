from __future__ import annotations

import pytest

from b2side.contracts import Action, DocumentStatus, Posting
from b2side.errors import PermanentError, UnknownDocumentError
from b2side.metrics import Metrics
from b2side.rules import parse_rule_set
from b2side.worker import Worker
from tests.conftest import NOON_KYIV, REPO_ROOT, make_document
from tests.fakes import FakeCoreBanking, FakeRules, FakeStore

RULES = parse_rule_set((REPO_ROOT / "config" / "rules" / "test.json").read_bytes())


def build(store: FakeStore, core: FakeCoreBanking, metrics: Metrics) -> Worker:
    return Worker(store, FakeRules(RULES), core, lambda: NOON_KYIV, metrics)


async def test_a_submitted_document_is_decided_by_the_rules(metrics: Metrics) -> None:
    store = FakeStore({1: make_document(1, amount_minor=50_000)})

    outcome = await build(store, FakeCoreBanking(), metrics).on_submitted(1)

    assert outcome == "ACCEPT"
    assert [(doc_id, d.action, d.rule_id) for doc_id, d in store.decisions] == [
        (1, Action.ACCEPT, "routine-payments")
    ]
    assert metrics.decisions.labels(action="ACCEPT", rule="routine-payments")._value.get() == 1


async def test_a_redelivered_submission_is_not_decided_again(metrics: Metrics) -> None:
    store = FakeStore({1: make_document(1, status=DocumentStatus.MANUAL)})

    assert await build(store, FakeCoreBanking(), metrics).on_submitted(1) == "already decided"
    assert store.decisions == []


async def test_an_accepted_document_is_posted_and_the_answer_recorded(metrics: Metrics) -> None:
    store = FakeStore({1: make_document(1, status=DocumentStatus.ACCEPTED)})
    core = FakeCoreBanking()

    assert await build(store, core, metrics).on_accepted(1) == "posted"
    assert core.posted == [1]
    assert store.postings == [(1, Posting(posted=True, reference="CBS-1", reason=None))]


async def test_a_refusal_by_core_banking_is_recorded_as_failed(metrics: Metrics) -> None:
    store = FakeStore({1: make_document(1, status=DocumentStatus.ACCEPTED)})
    core = FakeCoreBanking([Posting(posted=False, reference=None, reason="AM04 insufficient funds")])

    assert await build(store, core, metrics).on_accepted(1) == "failed"
    assert store.documents[1].status is DocumentStatus.FAILED


async def test_an_already_posted_document_is_not_sent_again(metrics: Metrics) -> None:
    store = FakeStore({1: make_document(1, status=DocumentStatus.POSTED)})
    core = FakeCoreBanking()

    assert await build(store, core, metrics).on_accepted(1) == "already posted"
    assert core.posted == []


async def test_an_accepted_event_for_a_document_in_review_is_a_permanent_error(metrics: Metrics) -> None:
    store = FakeStore({1: make_document(1, status=DocumentStatus.MANUAL)})

    with pytest.raises(PermanentError, match="document 1 is MANUAL, not ACCEPTED"):
        await build(store, FakeCoreBanking(), metrics).on_accepted(1)


@pytest.mark.parametrize("step", ["on_submitted", "on_accepted"])
async def test_an_unknown_document_is_a_permanent_error(step: str, metrics: Metrics) -> None:
    worker = build(FakeStore(), FakeCoreBanking(), metrics)

    with pytest.raises(UnknownDocumentError, match="document 9 does not exist"):
        await getattr(worker, step)(9)

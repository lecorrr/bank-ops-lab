"""The B2 worker: decides uploaded documents by the rules and sends accepted ones to the core
banking system. Both steps can run again for the same document without doing anything twice."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime

from b2side.contracts import Document, DocumentStatus
from b2side.errors import PermanentError, UnknownDocumentError
from b2side.metrics import Metrics
from b2side.ports import CoreBanking, DocumentStore, RulesSource
from b2side.rules import evaluate

LOG = logging.getLogger(__name__)

_FINAL_AFTER_POSTING = frozenset({DocumentStatus.POSTED, DocumentStatus.FAILED})


class Worker:
    def __init__(
        self,
        store: DocumentStore,
        rules: RulesSource,
        core_banking: CoreBanking,
        clock: Callable[[], datetime],
        metrics: Metrics,
    ) -> None:
        self._store = store
        self._rules = rules
        self._core_banking = core_banking
        self._clock = clock
        self._metrics = metrics

    async def on_submitted(self, document_id: int) -> str:
        document = await self._load(document_id)
        if document.status is not DocumentStatus.SUBMITTED:
            return "already decided"
        rule_set = self._rules.current()
        decision = evaluate(rule_set, document, self._clock())
        await self._store.record_decision(document_id, decision)
        self._metrics.decisions.labels(action=decision.action.value, rule=decision.rule_id).inc()
        LOG.info(
            "document %d decided %s by rule %s (rules %s)",
            document_id,
            decision.action,
            decision.rule_id,
            rule_set.version,
        )
        return decision.action.value

    async def on_accepted(self, document_id: int) -> str:
        document = await self._load(document_id)
        if document.status in _FINAL_AFTER_POSTING:
            return "already posted"
        if document.status is not DocumentStatus.ACCEPTED:
            raise PermanentError(f"document {document_id} is {document.status}, not ACCEPTED")
        started = time.monotonic()
        posting = await self._core_banking.post(document)
        self._metrics.cbs_seconds.observe(time.monotonic() - started)
        await self._store.record_posting(document_id, posting)
        result = "posted" if posting.posted else "failed"
        self._metrics.postings.labels(result=result).inc()
        LOG.info(
            "document %d %s by core banking (%s)", document_id, result, posting.reference or posting.reason
        )
        return result

    async def _load(self, document_id: int) -> Document:
        document = await self._store.load_document(document_id)
        if document is None:
            raise UnknownDocumentError(document_id)
        return document

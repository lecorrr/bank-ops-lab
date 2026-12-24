"""Prometheus metrics of the B2 side. One registry per process, so tests get their own."""

from __future__ import annotations

from dataclasses import dataclass

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


@dataclass(frozen=True)
class Metrics:
    registry: CollectorRegistry
    decisions: Counter
    postings: Counter
    cbs_seconds: Histogram
    message_failures: Counter
    outbox_published: Counter
    outbox_reopened: Counter
    relay_failures: Counter
    rules_version: Gauge
    rules_rejected: Counter
    statements_written: Counter
    statements_missing: Gauge

    @classmethod
    def create(cls) -> Metrics:
        registry = CollectorRegistry()
        return cls(
            registry=registry,
            decisions=Counter(
                "b2_decisions_total", "Rules decisions recorded", ["action", "rule"], registry=registry
            ),
            postings=Counter(
                "b2_postings_total", "Core banking answers recorded", ["result"], registry=registry
            ),
            cbs_seconds=Histogram(
                "b2_cbs_request_seconds",
                "Core banking posting latency",
                buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
                registry=registry,
            ),
            message_failures=Counter(
                "b2_message_failures_total",
                "Messages that could not be handled",
                ["queue", "kind"],
                registry=registry,
            ),
            outbox_published=Counter(
                "b2_outbox_published_total", "Outbox events confirmed by RabbitMQ", registry=registry
            ),
            outbox_reopened=Counter(
                "b2_outbox_reopened_total",
                "Events published again because their document had not moved",
                registry=registry,
            ),
            relay_failures=Counter(
                "b2_relay_failures_total", "Relay rounds that failed", ["kind"], registry=registry
            ),
            rules_version=Gauge(
                "b2_rules_version_info", "The rule set in use (value 1)", ["version"], registry=registry
            ),
            rules_rejected=Counter(
                "b2_rules_rejected_total", "Rule sets refused because they were invalid", registry=registry
            ),
            statements_written=Counter(
                "b2_statements_written_total", "Daily statements stored for clients", registry=registry
            ),
            statements_missing=Gauge(
                "b2_statements_missing", "Days that are over and have no statement yet", registry=registry
            ),
        )

    def show_rules_version(self, version: str) -> None:
        self.rules_version.clear()
        self.rules_version.labels(version=version).set(1)

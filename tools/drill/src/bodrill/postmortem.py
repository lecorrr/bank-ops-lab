"""The draft of a postmortem: the facts that the drill and Zabbix know, and the questions that only whoever
repaired the lab can answer."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from bodrill.incidents import Incident
from bodrill.monitoring import Alert
from bodrill.records import Drill

_ALERTS = 12


def minutes(since: datetime, until: datetime) -> str:
    count = max(1, round((until - since).total_seconds() / 60))
    return "1 minute" if count == 1 else f"{count} minutes"


def _clock(moment: datetime) -> str:
    return f"{moment.astimezone():%H:%M}"


def _a(noun: str) -> str:
    return f"an {noun}" if noun[0] in "aeio" else f"a {noun}"


def _timeline(drill: Drill, incident: Incident, alerts: Sequence[Alert]) -> list[str]:
    events = [
        (alert.at, f"Zabbix, {alert.severity}: {alert.name} ({alert.host}).") for alert in alerts[:_ALERTS]
    ]
    events += [
        (drill.began_at, f"{incident.start}."),
        (drill.reported, f"The {incident.reporter} reports it ({drill.ticket})."),
        (drill.over, f"The {incident.reporter} is served again."),
    ]
    lines = [f"- {_clock(at)} {text}" for at, text in sorted(events, key=lambda event: event[0])]
    if len(alerts) > _ALERTS:
        lines.append(f"- {len(alerts) - _ALERTS} more alerts, which Zabbix lists.")
    return lines


def _first_alert(drill: Drill, alerts: Sequence[Alert]) -> str:
    if not alerts:
        return "none"
    first = alerts[0]
    return f"{_clock(first.at)}, {minutes(drill.began_at, first.at)} after it began: {first.name}"


def draft(drill: Drill, incident: Incident, complaint: str, alerts: Sequence[Alert]) -> str:
    introduction = (
        f"{drill.ticket}, {drill.began_at.astimezone():%Y-%m-%d}. A [drill](../drills.md): the lab caused the"
        " incident itself, and the rest is what happened then."
    )
    return "\n".join(
        [
            f"# {incident.title}",
            "",
            _wrapped(introduction),
            "",
            "| | |",
            "|---|---|",
            f"| Environment | {drill.environment}, Business Online {drill.release} |",
            f"| Reported | {_clock(drill.reported)}, by {_a(incident.reporter)} |",
            f"| First alert | {_first_alert(drill, alerts)} |",
            f"| Over | {_clock(drill.over)}, {minutes(drill.began_at, drill.over)} after it began |",
            "",
            f"## What the {incident.reporter} saw",
            "",
            _wrapped(complaint, "> "),
            "",
            "## Timeline",
            "",
            *_timeline(drill, incident, alerts),
            "",
            "_Add what you checked and did, with the times._",
            "",
            "## Cause",
            "",
            _wrapped(incident.cause),
            "",
            "## How it was found",
            "",
            "_What pointed to the cause, and what cost time?_",
            "",
            "## Repair",
            "",
            "_What was done, and why this and not something else?_",
            "",
            "## What changes",
            "",
            "_What would have shown it earlier, kept it smaller or made the repair faster? One line each._",
            "",
            "- [ ] ",
            "",
        ]
    )


def _wrapped(text: str, prefix: str = "") -> str:
    return textwrap.fill(text, 110, initial_indent=prefix, subsequent_indent=prefix)


def highest_number(directory: Path) -> int:
    """Of the incidents that the postmortems tell of."""
    written = "".join(path.read_text(encoding="utf-8") for path in directory.glob("*.md"))
    return max(map(int, re.findall(r"INC-(\d{4})", written)), default=0)


def save(text: str, directory: Path, drill: Drill) -> Path:
    """Writes a draft under the day and the incident, and never over a postmortem that is there."""
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{drill.began_at.astimezone():%Y-%m-%d}-{drill.incident}"
    number = 1
    while True:
        path = directory / (f"{name}.md" if number == 1 else f"{name}-{number}.md")
        try:
            with path.open("x", encoding="utf-8") as file:
                file.write(text)
        except FileExistsError:
            number += 1
        else:
            return path

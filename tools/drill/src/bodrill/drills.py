"""A drill from its start to its postmortem. It causes an incident, says nothing but what a client would, and
later asks as a client whether it is over."""

from __future__ import annotations

import random
import textwrap
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bodrill import postmortem
from bodrill.errors import DrillError, NotServedError
from bodrill.incidents import INCIDENTS, Access, Incident
from bodrill.monitoring import Alert
from bodrill.postmortem import minutes
from bodrill.records import Drill, Records, SavedFacts, State

#: A fault shows at once, or something is not as the drill expects.
_SHOWS_WITHIN_S = 60
#: A client's program does not give up after one error, and Zabbix looks at how many there are.
_TRIES = 5
#: After a repair, Consul and Traefik take up to half a minute to send clients to a node again.
_SERVES_WITHIN_S = 45
_PAUSE_S = 5


@dataclass
class Drills:
    records: Records
    #: What a drill can reach of an environment.
    reach: Callable[[str], Access]
    #: What Zabbix noticed on a group of hosts between two moments.
    alerts: Callable[[str, datetime, datetime], Sequence[Alert]]
    #: Where the drafts go.
    postmortems: Path
    incidents: Sequence[Incident] = INCIDENTS
    say: Callable[[str], None] = print
    choose: Callable[[Sequence[Incident]], Incident] = random.choice
    sleep: Callable[[float], None] = time.sleep

    def start(self, key: str | None = None) -> None:
        if (current := self.records.current()) is not None:
            raise DrillError(
                f"{current.ticket} is not over: make drill-check asks the client, make drill-end stops it"
            )
        incident = self._incident(key) if key else self._next()
        lab = self.reach(incident.environment)
        try:
            lab.client.pay()
        except NotServedError as e:
            raise DrillError(
                f"{incident.environment} does not serve its clients as it is, so there is no drill: {e}"
            ) from e
        self.say("Preparing an incident. This takes up to three minutes.")
        release = lab.releases.current(incident.environment).name
        drill = self.records.start(incident.key, incident.environment, release)
        facts = SavedFacts(self.records, drill)
        try:
            incident.begin(lab, facts)
            if not self._shows(incident, lab, facts):
                raise DrillError("the fault does not show from the outside")
            for _ in range(_TRIES):
                _trouble(incident, lab, facts)
        except BaseException as failure:
            self.say("The incident did not come about. Putting everything back.")
            try:
                incident.clean_up(lab, facts)
            except DrillError as e:
                raise DrillError(
                    f"{failure}. Not everything is back either: {e}. make drill-end tries it again"
                ) from failure
            self.records.end(drill, "broke off")
            raise
        self.records.report(drill)
        self.say(self._ticket(drill, incident, lab))

    def check(self) -> None:
        """Asks as the client. When nothing remains, the drill is over and its postmortem has a draft."""
        drill, incident, lab, facts = self._open()
        if drill.state == "starting":
            raise DrillError(f"the start of {drill.ticket} broke off; make drill-end puts everything back")
        self.say(f"Asking as the {incident.reporter}. This can take a minute.")
        remains = self._remains(incident, lab, facts, _SERVES_WITHIN_S)
        if remains:
            since = minutes(drill.reported, self.records.now())
            self.say(f"{drill.ticket} is open, reported {since} ago.")
            self.say(f"The {incident.reporter} still has trouble with")
            self.say("\n".join(f"  - {trouble}" for trouble in remains))
            return
        complaint = incident.complaint(facts)
        left = self._close(drill, incident, lab, facts, "resolved")
        if left:
            self.say("\nLeft over from the incident, and gone now: " + "; ".join(left))
        self.say(f"\nRunbook: docs/runbooks/{incident.runbook}")
        self._draft(drill, incident, lab, complaint)

    def end(self) -> None:
        """Repairs what is left of the incident and closes the drill. The repair was the drill's own, so there
        is nothing to write up, only the command for another try."""
        drill, incident, lab, facts = self._open()
        self.say("Putting everything back.")
        if drill.state == "open":
            self._close(drill, incident, lab, facts, "given up")
            self.say(
                f"\ndocs/runbooks/{incident.runbook} leads to this cause and repairs it. To do that yourself:"
                f"\n\n    make drill DRILL={incident.key}"
            )
            return
        # The start broke off with the desktop. There has been no ticket, so there is nothing to tell.
        incident.clean_up(lab, facts)
        self.records.end(drill, "broke off")
        self.say(f"{drill.ticket} never began. The lab is as it was before.")

    def show(self) -> None:
        """The incidents there are, by what they look like, and how the last drill of each went."""
        last = {drill.incident: drill for drill in self.records.all()}
        for incident in self.incidents:
            self.say(f"{incident.key:<16} {incident.environment:<5} {incident.symptom}")
            self.say(f"{'':<22} {_outcome(last.get(incident.key))}")

    def _open(self) -> tuple[Drill, Incident, Access, SavedFacts]:
        drill = self.records.current()
        if drill is None:
            raise DrillError("no drill is open; make drill starts one")
        incident = self._incident(drill.incident)
        return drill, incident, self.reach(drill.environment), SavedFacts(self.records, drill)

    def _close(
        self, drill: Drill, incident: Incident, lab: Access, facts: SavedFacts, state: State
    ) -> list[str]:
        """Puts back what nobody has repaired, and tells the cause."""
        left = incident.clean_up(lab, facts)
        if left and (trouble := self._remains(incident, lab, facts, 4 * _SERVES_WITHIN_S)):
            raise DrillError(
                f"everything that the drill changed is back, and the {incident.reporter} still has trouble:"
                f" {trouble[0]}."
                f" make smoke ENV={drill.environment} says more"
            )
        self.records.end(drill, state)
        self.say(f"{drill.ticket} is {state}, {minutes(drill.began_at, drill.over)} after it began.\n")
        self.say(textwrap.fill(incident.cause, 100))
        return left

    def _draft(self, drill: Drill, incident: Incident, lab: Access, complaint: str) -> None:
        note = ""
        alerts: Sequence[Alert] = []
        try:
            alerts = self.alerts(lab.environment.host_group, drill.began_at, drill.over)
        except DrillError as e:
            note = f"\nThe alerts are missing in it: {e}"
        path = postmortem.save(postmortem.draft(drill, incident, complaint, alerts), self.postmortems, drill)
        self.say(
            f"Postmortem: docs/postmortems/{path.name} has the facts so far, and the rest is yours.{note}"
        )

    def _ticket(self, drill: Drill, incident: Incident, lab: Access) -> str:
        environment = lab.environment
        complaint = textwrap.indent(textwrap.fill(incident.complaint(drill.facts), 90), "    ")
        advice = textwrap.fill(
            "Find the cause and repair it. docs/runbooks/README.md says where to begin. Note what you check"
            " and when, because the postmortem asks for it. make drill-check tells whether the"
            f" {incident.reporter} is served again, and make drill-end stops the drill.",
            100,
        )
        who = f"{environment.client_name} ({environment.client_code}), who uses {environment.web}"
        if incident.reporter == "operator":
            who = f"An operator of the back office, {environment.backoffice}"
        attached = f"\n\n    Attached: {drill.facts['file']}" if "file" in drill.facts else ""
        return (
            f"\n{drill.ticket}, {drill.reported.astimezone():%Y-%m-%d %H:%M}, {environment.name}\n"
            f"{who}:\n\n"
            f"{complaint}{attached}\n\n{advice}"
        )

    def _incident(self, key: str) -> Incident:
        for incident in self.incidents:
            if incident.key == key:
                return incident
        raise DrillError(f"there is no incident {key}; make drills lists them")

    def _next(self) -> Incident:
        """One that has not been resolved yet, or else the one that was so the longest ago."""
        last = {drill.incident: drill.number for drill in self.records.all() if drill.state == "resolved"}
        new = [incident for incident in self.incidents if incident.key not in last]
        return self.choose(new) if new else min(self.incidents, key=lambda incident: last[incident.key])

    def _shows(self, incident: Incident, lab: Access, facts: SavedFacts) -> bool:
        waited = 0
        while not _trouble(incident, lab, facts):
            if waited >= _SHOWS_WITHIN_S:
                return False
            self.sleep(_PAUSE_S)
            waited += _PAUSE_S
        return True

    def _remains(self, incident: Incident, lab: Access, facts: SavedFacts, within_s: int) -> list[str]:
        """What a client still runs into after this much time, or nothing as soon as that is so."""
        waited = 0
        while (found := _trouble(incident, lab, facts)) and waited < within_s:
            self.sleep(_PAUSE_S)
            waited += _PAUSE_S
        return found


def _trouble(incident: Incident, lab: Access, facts: SavedFacts) -> list[str]:
    try:
        return incident.remains(lab, facts)
    except NotServedError as e:
        return [str(e)]


def _outcome(last: Drill | None) -> str:
    if last is None:
        return "not tried yet"
    day = f"{last.began_at.astimezone():%Y-%m-%d}"
    if last.state == "resolved":
        return f"{last.ticket}, {day}: resolved after {minutes(last.began_at, last.over)}"
    return f"{last.ticket}, {day}: {last.state}"

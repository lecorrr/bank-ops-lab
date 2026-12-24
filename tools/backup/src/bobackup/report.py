"""Tells Zabbix how the last trial restore went. Whether there is a backup it asks Oracle itself, but a
restore happens in a container that it does not know."""

from __future__ import annotations

from bobackup.podman import Podman
from bobackup.records import Trials

_MONITORING = "mon01"
_HOST = "oracle"


def report(podman: Podman, trials: Trials) -> str | None:
    """Sends the time of the last good restore and what is wrong with the newest one. Returns the reason when
    Zabbix has not taken them: that is no reason for a restore to fail."""
    done = trials.all()
    if not done:
        return None
    lines = [f'{_HOST} bankops.restore.problem "{_quoted(done[-1].problem or "none")}"']
    good = trials.last_good()
    if good:
        lines.append(f"{_HOST} bankops.restore.proven {int(good.ended_at.timestamp())}")
    sent = podman.exec(
        _MONITORING,
        # The agent's settings name the server and the key that Zabbix wants to see.
        ["zabbix_sender", "--config", "/etc/zabbix/zabbix_agent2.conf", "--input-file", "-"],
        "\n".join(lines) + "\n",
    )
    return None if sent.code == 0 else (sent.err.strip() or sent.out.strip())


def _quoted(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

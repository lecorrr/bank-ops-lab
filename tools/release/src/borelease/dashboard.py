"""Marks deployments on the lab's Grafana dashboards, so that a graph shows which change came with a
release. The dashboards draw what carries the tag deployment and their environment's name."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from borelease.environments import Deployment

# mon01's web port on the desktop (zabbix_frontend_port), and Grafana's path there.
GRAFANA = "http://127.0.0.1:8090/grafana"


def _milliseconds(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def mark(deployment: Deployment, password_file: Path, grafana: str) -> str | None:
    """Adds the deployment to the dashboards. Returns why it could not, since a dashboard is no reason
    to call a deployment failed."""
    body = {
        "time": _milliseconds(deployment.started_at),
        "timeEnd": _milliseconds(deployment.finished_at or deployment.started_at),
        "tags": ["deployment", deployment.environment, deployment.action, deployment.result],
        "text": f"{deployment.action} {deployment.replaces} -> {deployment.release}: {deployment.result}",
    }
    try:
        login = base64.b64encode(b"admin:" + password_file.read_bytes().strip()).decode()
        request = urllib.request.Request(  # noqa: S310 (loopback)
            f"{grafana}/api/annotations",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Basic {login}"},
        )
        with urllib.request.urlopen(request, timeout=10):  # noqa: S310
            return None
    except urllib.error.HTTPError as e:
        e.close()  # it is the open response as well
        return f"Grafana answers {e.code}"
    except OSError as e:
        return f"Grafana cannot be asked: {e}"

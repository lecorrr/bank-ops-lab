"""Where the lab has what a drill needs: the addresses of an environment, its clients, the secrets and the
lab CA. It reads the files that Ansible and the smoke test read, so nothing is said twice."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from bodrill.errors import DrillError

REPO = Path(__file__).resolve().parents[4]
STATE = Path(os.environ.get("BANKOPS_LAB_STATE", Path.home() / ".local/share/bank-ops-lab"))

_INVENTORY = "infra/ansible/inventories/lab"


@dataclass(frozen=True)
class Payee:
    iban: str
    name: str
    tax_id: str


@dataclass(frozen=True)
class Environment:
    name: str
    #: The pluggable database, which is also the name of its service.
    pdb: str
    #: What a client and an operator open: https://bo.localhost:8443
    web: str
    backoffice: str
    #: The lab host with the environment's Nginx.
    edge: str
    rabbit_api: str
    rabbit_vhost: str
    #: The hosts of the environment in Zabbix.
    host_group: str
    client_code: str
    client_name: str
    payer_iban: str
    payee: Payee
    #: Its payments are rejected by the rules at any time of the day, without an operator.
    blocked_payee: Payee


class Lab:
    def __init__(self, repo: Path = REPO, state: Path = STATE) -> None:
        self.repo = repo
        self.state = state

    @property
    def pki(self) -> Path:
        return self.state / "pki"

    @property
    def zabbix_api(self) -> str:
        port = self._yaml(f"{_INVENTORY}/group_vars/all/zabbix.yml")["zabbix_frontend_port"]
        return f"http://127.0.0.1:{port}/api_jsonrpc.php"

    @property
    def rabbit_admin(self) -> str:
        defaults = self._yaml("infra/ansible/roles/rabbitmq_cluster/defaults/main.yml")
        return str(defaults["rabbitmq_cluster_admin_user"])

    def secret(self, name: str) -> str:
        path = self.state / "secrets" / name
        try:
            return path.read_text(encoding="utf-8").strip()
        except FileNotFoundError as e:
            raise DrillError(f"{path} is missing; make lab creates it") from e

    def environment(self, name: str) -> Environment:
        variables = self._yaml(f"{_INVENTORY}/group_vars/all/lab.yml")
        env = variables["bo_environments"][name]
        client = self._yaml("config/lab-data.yml")["clients"][0]
        payee, blocked = self._payees(name)
        return Environment(
            name=name,
            pdb=env["oracle_pdb"],
            web=f"https://{env['web_host']}:{env['edge_port']}",
            backoffice=f"https://{env['backoffice_host']}:{env['edge_port']}",
            edge=self._edge(name),
            rabbit_api=f"http://127.0.0.1:{env['rabbit_api_port']}",
            rabbit_vhost=variables["rabbitmq_vhost"],
            host_group=f"bankops/{name}",
            client_code=client["code"],
            client_name=client["name"],
            payer_iban=client["accounts"][0]["iban"],
            payee=payee,
            blocked_payee=blocked,
        )

    def _payees(self, environment: str) -> tuple[Payee, Payee]:
        """One whom the rules let through, and one on their block list."""
        payees = [Payee(**payee) for payee in self._yaml("config/lab-data.yml")["payees"]]
        rules = json.loads((self.repo / f"config/rules/{environment}.json").read_text(encoding="utf-8"))
        blocked = {
            iban
            for rule in rules["rules"]
            if rule["action"] == "REJECT"
            for iban in rule["when"].get("payee_iban_in", [])
        }
        return (
            next(payee for payee in payees if payee.iban not in blocked),
            next(payee for payee in payees if payee.iban in blocked),
        )

    def _edge(self, environment: str) -> str:
        groups = self._yaml(f"{_INVENTORY}/hosts.yml")["all"]["children"]
        (host,) = groups["edge"]["hosts"].keys() & groups[environment]["hosts"].keys()
        return str(host)

    def _yaml(self, path: str) -> Any:
        return yaml.safe_load((self.repo / path).read_text(encoding="utf-8"))

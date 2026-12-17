# bank-ops-lab

A corporate internet banking system and the operations around it, small enough to run on one
Linux desktop and real enough to break and repair. Clients upload payment orders (ISO 20022
pain.001) to a REST API, rules decide what is processed automatically, operators review the
rest in a back office, and accepted payments are posted to a core banking simulator.

The point is the operations side: two environments installed by Ansible on Oracle Linux hosts,
a WildFly pair behind Traefik and Nginx, Tomcat behind Apache, an Oracle schema with least
privilege per application, a RabbitMQ cluster with quorum queues, Consul for discovery and
configuration with ACLs on, the Python services as Podman Quadlet units, Zabbix watching
every host, Filebeat, Logstash, Elasticsearch and Kibana for the logs, and Grafana over both.

## What runs

| Part | prod | test |
|---|---|---|
| Edge: Nginx (TLS, rate limit) and Traefik (routes from Consul) | edge01 | test01 |
| bo-web, the client API (Jakarta EE on WildFly 42) | app01, app02 | test01 |
| Back office (Apache httpd with basic auth, AJP to Tomcat 10.1) | bo01 | test01 |
| B2 relay and worker (Python: outbox to RabbitMQ, rules, postings) | Podman | Podman |
| cbs-sim, the core banking simulator (FastAPI, SQLite ledger) | Podman | Podman |
| Oracle Database Free 23.26 | PDB BOPROD | PDB BOTEST |
| RabbitMQ 4.4, quorum queues and a dead-letter queue | 3 nodes | 1 node |
| Consul 2.1, ACLs deny by default; rules in the KV store | 3 servers | 1 server |
| Zabbix 7.0 LTS on PostgreSQL 16, agent 2 on every host; alerts by mail and Telegram | mon01 | mon01 |
| Grafana 13.4 with the Zabbix plugin and the lab's logs, behind the Zabbix frontend's Nginx | mon01 | mon01 |
| Elasticsearch 9.6 (one node, TLS from the lab CA), Kibana and Logstash | log01 | log01 |
| Filebeat, shipping each host's logs to Logstash over mutual TLS | edge01, app01, app02, bo01 | test01 |
| Filebeat for the desktop services' logs, from the journal | filebeat-desktop | filebeat-desktop |

The hosts are Oracle Linux 9 containers with systemd and SSH, so Ansible treats them as
servers. [ARCHITECTURE.md](ARCHITECTURE.md) has the data flow, ports, decisions and the threat
model.

## Quick start

On Ubuntu 26.04 with rootless Podman 5, uv and a JDK 21 or newer:

```bash
make site              # first run 25 to 45 minutes, about 7 GB of downloads
make smoke ENV=prod    # one payment end to end through the edge
make smoke ENV=test
```

Step by step, with the URLs and where the generated credentials live: [docs/setup.md](docs/setup.md).

## Layout

```
apps/            Java: bo-core (domain, JDBC), bo-web (client API), bo-backoffice
db/              Oracle: DBA script for users and roles, Flyway migrations
services/        Python: b2-side (relay, worker) and cbs-sim, each with its Containerfile
config/          Lab clients and accounts, B2 rule sets per environment
infra/ansible/   Inventory, roles and playbooks for the whole lab
infra/images/    The Oracle Linux 9 host image
tools/           smoke.py, the end-to-end check
```

## Checks

`make check` runs what the pipeline runs: the Maven build with an Oracle integration test in
Testcontainers, ruff, strict mypy and pytest for both Python services, and ansible-lint with
the production profile. In CI the Python suites also run against real RabbitMQ and Oracle.

## Roadmap

- 0.2: monitoring and logs: Zabbix 7.0 LTS with agents on every host, alerting, Nginx, Apache,
  Tomcat, WildFly, RabbitMQ, Consul, Oracle, checks of the API through the edge, and the payment
  flow (payments stuck in B2 or waiting for review, the outbox); the logs of every environment
  host and of the desktop services in Elasticsearch through Filebeat and Logstash, which Zabbix
  watches for logs that stop arriving; Grafana dashboards over both
- 0.3: OKD 4 on a single node, with bo-web deployed there as well
- 0.4: vendor-style releases rolled from test to prod with a database migration, a smoke test and rollback
- 0.5: incident drills with runbooks and postmortems

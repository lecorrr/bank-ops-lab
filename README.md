# bank-ops-lab

[![ci](https://github.com/lecorrr/bank-ops-lab/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lecorrr/bank-ops-lab/actions/workflows/ci.yml)

A corporate internet banking system and the operations around it, small enough to run on one
Linux desktop and real enough to break and repair. Clients upload payment orders (ISO 20022
pain.001) to a REST API, rules decide what is processed automatically, operators review the
rest in a back office, and accepted payments are posted to a core banking simulator. Every account gets
a statement of each day (camt.053).

The point is the operations side: two environments installed by Ansible on Oracle Linux hosts,
a WildFly pair behind Traefik and Nginx, Tomcat behind Apache, an Oracle schema with least
privilege per application, a RabbitMQ cluster with quorum queues, Consul for discovery and
configuration with ACLs on, the Python services as Podman Quadlet units, Zabbix watching
every host, Filebeat, Logstash, Elasticsearch and Kibana for the logs, and Grafana over both.

[A tour in eight pictures](docs/tour.md) shows it at work.

## What runs

| Part | prod | test |
|---|---|---|
| Edge: Nginx (TLS, rate limit) and Traefik (routes from Consul) | edge01 | test01 |
| bo-web, the client API (Jakarta EE on WildFly 42) | app01, app02 | test01 |
| Back office (Apache httpd with basic auth, AJP to Tomcat 10.1) | bo01 | test01 |
| B2 relay and worker (Python: outbox to RabbitMQ, rules, postings, statements) | Podman | Podman |
| cbs-sim, the core banking simulator (FastAPI, SQLite ledger) | Podman | Podman |
| Oracle Database Free 23.26, backed up every day; a backup is restored and compared every week | PDB BOPROD | PDB BOTEST |
| RabbitMQ 4.4, quorum queues and a dead-letter queue | 3 nodes | 1 node |
| Consul 2.1, ACLs deny by default; rules in the KV store | 3 servers | 1 server |
| Zabbix 7.0 LTS on PostgreSQL 16, agent 2 on every host; alerts by mail and Telegram | mon01 | mon01 |
| Grafana 13.4 with the Zabbix plugin and the lab's logs, behind the Zabbix frontend's Nginx | mon01 | mon01 |
| Elasticsearch 9.6 (one node, TLS from the lab CA), Kibana and Logstash | log01 | log01 |
| Filebeat, shipping each host's logs to Logstash over mutual TLS | edge01, app01, app02, bo01 | test01 |
| Filebeat for the desktop services' logs, from the journal | filebeat-desktop | filebeat-desktop |
| OKD 4.22 on one node, in a VM through CRC 2.64.0, started on demand; its two bo-web pods then serve test's clients | | `make okd-up` |

The hosts are Oracle Linux 9 containers with systemd and SSH, so Ansible treats them as
servers. [ARCHITECTURE.md](ARCHITECTURE.md) has the data flow, ports, decisions and the threat
model.

## Quick start

On Ubuntu 26.04 with rootless Podman 5 and uv:

```bash
git clone https://github.com/lecorrr/bank-ops-lab.git && cd bank-ops-lab
make site              # downloads 11 GB the first time, which took 23 minutes
make smoke ENV=prod    # one payment end to end through the edge
make smoke ENV=test
```

The lab uses about 10 GiB of memory and starts at boot. `make down` switches it off, also for the
next boot, and `make up` brings it back. For its databases to end cleanly at every shutdown, install
one small system service: [docs/setup.md](docs/setup.md), section 7.

Step by step, with the URLs and where the generated credentials live: [docs/setup.md](docs/setup.md).
Installing a release, first in test, then in prod, and going back: [docs/releases.md](docs/releases.md).
When something does not work: [runbooks](docs/runbooks) to begin with, and [postmortems](docs/postmortems)
of what went wrong so far. `make drill` breaks something on purpose and leaves you with a client's
complaint: [docs/drills.md](docs/drills.md).
OKD is separate and runs on demand (`make okd-setup` once, then `make okd-up` and `make okd-down`):
section 5 there. `make okd-up` also builds and deploys test's bo-web on it, and test's edge sends
its clients there for as long as OKD runs.

## Layout

```
apps/            Java: bo-core (domain, JDBC), bo-web (client API), bo-backoffice; its own changelog
db/              Oracle: DBA script for users and roles, Flyway migrations
services/        Python: b2-side (relay, worker) and cbs-sim, each with its Containerfile
config/          Lab clients and accounts, B2 rule sets per environment
infra/ansible/   Inventory, roles and playbooks for the whole lab
infra/images/    The Oracle Linux 9 host image
infra/systemd/   The system service that stops the lab before a shutdown, installed by hand
tools/           smoke.py, the end-to-end check; traffic.py, an ordinary day's payments; screenshots.py;
                 remove.sh, which deletes the lab
tools/release/   Builds the applications' release packages, installs them and takes them back
tools/drill/     Causes incidents to practise on, checks the repair and drafts the postmortem
tools/backup/    Backs Oracle up, restores the backup to prove it, and brings lost data back
tools/okd/       Python helpers for the desktop: OKD's ports kept on loopback, memory guarded, hosts stopped
```

## Checks

`make check` runs what the pipeline runs: the Maven build with an Oracle integration test in
Testcontainers, ruff, strict mypy and pytest for the Python services and tools, shellcheck, and ansible-lint
with the production profile. In CI the Python suites also run against real RabbitMQ and Oracle, and
`make okd-image` builds bo-web's image for OKD and starts it under OKD's restrictions: a UID the
image does not know, no capabilities, a read-only root file system. The backups are restored on every
push: into a copy beside the database, in its place after its files are gone, and in a new lab.

`make scan` looks for secrets in every commit and for known vulnerabilities in the libraries and images. The
pipeline does that on every push, and all of it again once a week, when nothing has been pushed.

## Built again from nothing

On 25 December 2026 the lab was deleted, with its images, and built again on the same desktop (24 threads, 30 GiB of
memory) from this repository and an encrypted copy that `make export` had written:

| Step | Time | Download |
|---|---|---|
| `git clone` and `make site` | 22 min 49 s | 10.8 GB |
| `make restore` | 2 min 46 s | 0.2 GB |
| Every table and both ledgers compared with what was there: all 5877 rows are the same | 2 s | |
| `make middleware apps`, for the new lab's passwords | 1 min 7 s | 0.1 GB |
| `make smoke` in prod and in test | 5 s | |
| **From the empty desktop to the last payment** | **26 min 49 s** | **11.0 GB** |

The first attempt had failed two hours before, because 0.7.0 could not be installed on a new desktop
([postmortem](docs/postmortems/2026-12-25-no-new-lab.md)). Two faults showed only the next day: two accounts got no
statement ([postmortem](docs/postmortems/2026-12-26-no-statements.md)), and on OKD, whose VM had stayed, bo-web still
had the database password of the old lab.

# Changelog

## 0.1.0 - 2026-12-11

First version: the system, two environments and the automation that builds them.

- bo-web: pain.001.001.09 upload with per-client idempotency, payer ownership checks, document
  queries; token authentication; health endpoints.
- Back office: review queue, approve and reject with CSRF protection, document history.
- Oracle schema with Flyway migrations, PL/SQL workflow packages and one least-privilege user
  per application.
- B2 relay (transactional outbox to RabbitMQ with publisher confirms) and worker (rules from
  Consul KV, postings to the core banking simulator with idempotency keys, retries in place,
  dead-lettering).
- cbs-sim: idempotent postings, account refusals and fault injection.
- Ansible: Oracle Linux 9 hosts as systemd containers; WildFly 42, Tomcat 10.1, Apache, Nginx,
  Traefik and Consul agents on them; Oracle Database Free, a 3-node RabbitMQ cluster and Consul
  servers with ACLs as Quadlet units; a lab CA; per-machine secrets; rolling deploys with
  Consul maintenance mode.
- `tools/smoke.py`: one payment end to end through the edge, including back office approval.
- CI: Maven build with an Oracle integration test, Python suites against real RabbitMQ and
  Oracle, ansible-lint.

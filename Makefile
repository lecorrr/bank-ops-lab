# One entry point for the checks, the build and the lab. Run it from the repository root.
SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

ENV ?= prod
PLAYBOOK := cd infra/ansible && uv run --locked ansible-playbook
# The crc of the version in versions.yml, which make okd-setup installs.
CRC := $(HOME)/.local/share/bank-ops-lab/bin/crc
BO_RELEASE := uv run --locked --no-dev --project tools/release bo-release

.PHONY: help check lint-ansible build package fetch site lab middleware hosts apps logging monitoring \
	telegram smoke up down okd-setup okd-up okd-smoke okd-down okd-image

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

check: ## Everything the pipeline runs (Oracle and RabbitMQ tests skip unless TEST_* is set)
	cd apps && ./mvnw -B -ntp verify
	$(MAKE) -C services/b2-side check
	$(MAKE) -C services/cbs-sim check
	$(MAKE) -C tools/okd check
	$(MAKE) -C tools/release check
	$(MAKE) lint-ansible

lint-ansible: ## ansible-lint and a syntax check of every playbook
	cd infra/ansible && uv run --locked ansible-lint
	$(PLAYBOOK) --syntax-check playbooks/site.yml playbooks/up.yml playbooks/down.yml \
		playbooks/okd.yml playbooks/okd-down.yml playbooks/okd-image.yml

build: ## Build the two WARs that the apps playbook deploys
	cd apps && ./mvnw -B -ntp -DskipITs package

package: build ## Build the Business Online package into dist/, unsigned; the pipeline names the TAG it is for
	$(BO_RELEASE) build $${TAG:+--tag "$$TAG"}

fetch: ## Download a published package and check it: make fetch RELEASE=0.1.0
	$(BO_RELEASE) fetch "$${RELEASE:?says which version, for example make fetch RELEASE=0.1.0}"

site: build ## The whole lab: desktop, middleware, hosts, applications and monitoring
	$(PLAYBOOK) playbooks/site.yml

lab: ## Stage 1: prerequisites, secrets, lab CA, downloads, the Oracle Linux hosts
	$(PLAYBOOK) playbooks/lab.yml

middleware: ## Stage 2: Oracle, RabbitMQ, Consul and the core banking simulator as Quadlet units
	$(PLAYBOOK) playbooks/middleware.yml

hosts: ## Stage 3: WildFly, Tomcat, Apache, Nginx, Traefik and Consul agents on the hosts
	$(PLAYBOOK) playbooks/hosts.yml

apps: build ## Stage 4: rules, B2 services, bo-web (rolling) and the back office
	$(PLAYBOOK) playbooks/apps.yml

logging: ## Stage 5: Elasticsearch, Kibana and Logstash on log01, Filebeat on the hosts and the desktop
	$(PLAYBOOK) playbooks/logging.yml

monitoring: ## Stage 6: Zabbix and Grafana on mon01, Mailpit, agents on every host
	$(PLAYBOOK) playbooks/monitoring.yml

telegram: ## Connect Zabbix alerts to a Telegram bot (asks for its token), then run make monitoring
	uv run tools/telegram_setup.py

smoke: ## A payment end to end through the edge: make smoke ENV=prod|test
	uv run tools/smoke.py --env $(ENV)

down: ## Switch the whole lab off, OKD included; it stays off after a reboot, until make up
	$(PLAYBOOK) playbooks/down.yml

up: ## Switch the lab on again and wait until it answers; from then on it starts at boot
	$(PLAYBOOK) playbooks/up.yml

okd-setup: ## OKD, once per desktop: CRC and its settings, then crc setup (asks for your password)
	$(PLAYBOOK) playbooks/okd.yml --tags host
	$(CRC) setup

okd-up: build ## Start OKD (10 minutes or more), deploy test's bo-web there, and check both
	$(PLAYBOOK) playbooks/okd.yml

okd-smoke: ## A payment end to end with bo-web on OKD, through OKD's router
	uv run tools/smoke.py --okd

okd-down: ## Stop OKD and give its memory back
	$(PLAYBOOK) playbooks/okd-down.yml

okd-image: build ## Build bo-web's image for OKD with podman and start it as OKD would, without a cluster
	$(PLAYBOOK) playbooks/okd-image.yml $(if $(OJDBC),-e okd_bo_web_driver=$(OJDBC))

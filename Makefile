# One entry point for the checks, the build and the lab. Run it from the repository root.
SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

ENV ?= prod
PLAYBOOK := cd infra/ansible && uv run --locked ansible-playbook
# The crc of the version in versions.yml, which make okd-setup installs.
CRC := $(HOME)/.local/share/bank-ops-lab/bin/crc
BO_RELEASE := uv run --locked --no-dev --project tools/release bo-release
BO_DRILL := uv run --locked --no-dev --project tools/drill bo-drill
# The version in the sources, which make build builds.
APPS_VERSION = $(shell sed -n '0,/<version>/s/.*<version>\(.*\)<\/version>.*/\1/p' apps/pom.xml)

.PHONY: help check scan lint-ansible build package fetch deploy rollback repair-schema releases site lab \
	certificates middleware hosts apps logging monitoring telegram smoke sql drill drill-check drill-end drills \
	up down okd-setup okd-up okd-smoke okd-down okd-image

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

check: ## What the pipeline tests (Oracle and RabbitMQ tests skip unless TEST_* is set)
	cd apps && ./mvnw -B -ntp verify
	$(MAKE) -C services/b2-side check
	$(MAKE) -C services/cbs-sim check
	$(MAKE) -C tools/okd check
	$(MAKE) -C tools/release check
	$(MAKE) -C tools/drill check
	$(MAKE) lint-ansible

scan: ## Secrets in the history and known vulnerabilities, as the pipeline looks for them; downloads its data
	tools/scan.sh

lint-ansible: ## ansible-lint and a syntax check of every playbook
	cd infra/ansible && uv run --locked ansible-lint
	$(PLAYBOOK) --syntax-check playbooks/site.yml playbooks/up.yml playbooks/down.yml \
		playbooks/okd.yml playbooks/okd-down.yml playbooks/okd-image.yml playbooks/repair-schema.yml \
		playbooks/certificates.yml

build: ## Build the two WARs from the sources
	cd apps && ./mvnw -B -ntp -DskipITs package

package: build ## Build the Business Online package into dist/, unsigned; the pipeline names the TAG it is for
	$(BO_RELEASE) build $${TAG:+--tag "$$TAG"}

fetch: ## Download a published package and check it: make fetch RELEASE=0.1.0
	$(BO_RELEASE) fetch "$${RELEASE:?says which version, for example make fetch RELEASE=0.1.0}"

# These three have no default environment: naming it is part of the decision.
named_env = $(if $(filter file,$(origin ENV)),$(error name the environment, for example make $@ ENV=test))

deploy: ## Install a release: make deploy ENV=test RELEASE=0.2.0, and once it passed there, ENV=prod
	$(named_env)
	$(BO_RELEASE) deploy "$(ENV)" "$${RELEASE:?says which one, for example make deploy ENV=test RELEASE=0.2.0}"

rollback: ## Put the release before back: make rollback ENV=prod
	$(named_env)
	$(BO_RELEASE) rollback "$(ENV)" $${RELEASE:+"$$RELEASE"}

repair-schema: ## Let migrations go on after a failed one, whose changes you have undone: ENV=test
	$(named_env)
	$(PLAYBOOK) playbooks/repair-schema.yml -e bo_only_env="$(ENV)"

releases: ## What each environment runs, and the last deployments
	$(BO_RELEASE) status

site: ## The whole lab: desktop, middleware, hosts, applications and monitoring
	$(PLAYBOOK) playbooks/site.yml

lab: ## Stage 1: prerequisites, secrets, lab CA, downloads, the Oracle Linux hosts
	$(PLAYBOOK) playbooks/lab.yml

certificates: ## Renew the certificates that are in their last 30 days; a timer runs this every day
	$(PLAYBOOK) playbooks/certificates.yml

middleware: ## Stage 2: Oracle, RabbitMQ, Consul and the core banking simulator as Quadlet units
	$(PLAYBOOK) playbooks/middleware.yml

hosts: ## Stage 3: WildFly, Tomcat, Apache, Nginx, Traefik and Consul agents on the hosts
	$(PLAYBOOK) playbooks/hosts.yml

apps: ## Stage 4: each environment's release: schema, rules, B2 services, bo-web (rolling), back office
	$(PLAYBOOK) playbooks/apps.yml

logging: ## Stage 5: Elasticsearch, Kibana and Logstash on log01, Filebeat on the hosts and the desktop
	$(PLAYBOOK) playbooks/logging.yml

monitoring: ## Stage 6: Zabbix and Grafana on mon01, Mailpit, agents on every host
	$(PLAYBOOK) playbooks/monitoring.yml

telegram: ## Connect Zabbix alerts to a Telegram bot (asks for its token), then run make monitoring
	uv run tools/telegram_setup.py

smoke: ## A payment end to end through the edge: make smoke ENV=prod|test
	uv run tools/smoke.py --env $(ENV)

sql: ## SQL*Plus in an environment's database, as its DBA: make sql ENV=test
	$(named_env)
	podman exec -i oracle sh -c 'cat > /tmp/console.sql' < db/admin/console.sql
	env=$(ENV); podman exec -it -e ORACLE_PDB_SID="BO$${env^^}" oracle sqlplus / as sysdba @/tmp/console.sql

drill: ## Break something and print what a client reports; DRILL=uploads-hang picks the incident
	$(BO_DRILL) start $(DRILL)

drill-check: ## Is the client served again? Then the drill is over, and its postmortem has a draft
	$(BO_DRILL) check

drill-end: ## Stop the drill: put everything back and say what it was
	$(BO_DRILL) end

drills: ## The incidents by what they look like, and how the last drill of each went
	$(BO_DRILL) list

down: ## Switch the whole lab off, OKD included; it stays off after a reboot, until make up
	$(PLAYBOOK) playbooks/down.yml

up: ## Switch the lab on again and wait until it answers; from then on it starts at boot
	$(PLAYBOOK) playbooks/up.yml

okd-setup: ## OKD, once per desktop: CRC and its settings, then crc setup (asks for your password)
	$(PLAYBOOK) playbooks/okd.yml --tags host
	$(CRC) setup

okd-up: ## Start OKD (10 minutes or more), deploy test's bo-web there, and check both
	$(PLAYBOOK) playbooks/okd.yml

okd-smoke: ## A payment end to end with bo-web on OKD, through OKD's router
	uv run tools/smoke.py --okd

okd-down: ## Stop OKD and give its memory back
	$(PLAYBOOK) playbooks/okd-down.yml

okd-image: build ## Build bo-web's image for OKD with podman and start it as OKD would, without a cluster
	$(PLAYBOOK) playbooks/okd-image.yml -e bo_version=$(APPS_VERSION) \
		-e bo_web_war=$(CURDIR)/apps/bo-web/target/bo-web-$(APPS_VERSION).war \
		$(if $(OJDBC),-e okd_bo_web_driver=$(OJDBC))

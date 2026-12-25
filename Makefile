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
BO_BACKUP := uv run --locked --no-dev --project tools/backup bo-backup
# The version in the sources, which make build builds.
APPS_VERSION = $(shell sed -n '0,/<version>/s/.*<version>\(.*\)<\/version>.*/\1/p' apps/pom.xml)

.PHONY: help check scan lint-ansible lint-scripts build package fetch deploy rollback repair-schema releases site lab \
	certificates middleware hosts apps logging monitoring telegram smoke sql dba backup backups trial-restore \
	copy copy-sql copy-rows copy-end restore export drill drill-check drill-end drills traffic screenshots \
	up down remove okd-setup okd-up okd-smoke okd-down okd-image

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

check: ## What the pipeline tests (Oracle and RabbitMQ tests skip unless TEST_* is set)
	cd apps && ./mvnw -B -ntp verify
	$(MAKE) -C services/b2-side check
	$(MAKE) -C services/cbs-sim check
	$(MAKE) -C tools/okd check
	$(MAKE) -C tools/release check
	$(MAKE) -C tools/drill check
	$(MAKE) -C tools/backup check
	$(MAKE) lint-ansible
	$(MAKE) lint-scripts

scan: ## Secrets in the history and known vulnerabilities, as the pipeline looks for them; downloads its data
	tools/scan.sh

lint-ansible: ## ansible-lint and a syntax check of every playbook
	cd infra/ansible && uv run --locked ansible-lint
	$(PLAYBOOK) --syntax-check playbooks/site.yml playbooks/up.yml playbooks/down.yml \
		playbooks/okd.yml playbooks/okd-down.yml playbooks/okd-image.yml playbooks/repair-schema.yml \
		playbooks/certificates.yml

# The ruff and mypy of a package, as the scripts have no lock file of their own.
lint-scripts: ## ruff, mypy and shellcheck over the scripts that belong to no package
	uv run --locked --project tools/okd ruff format --check tools/*.py
	uv run --locked --project tools/okd ruff check tools/*.py
	uv run --locked --project tools/okd --with httpx==0.29.0 --with playwright==1.66.0 --with types-PyYAML==6.0.12.20261223 \
		python -m mypy --strict tools/*.py
	uvx --from shellcheck-py==0.12.0.1 shellcheck $$(git ls-files '*.sh')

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

sql: ## SQL*Plus in an environment's database, to look and not to change: make sql ENV=test
	$(named_env)
	tools/console.sh "$(ENV)"

dba: ## SQL*Plus as the DBA, for a repair that a runbook gives: make dba ENV=test
	$(named_env)
	tools/console.sh "$(ENV)" --dba

backup: ## Back Oracle and the core banking ledgers up now; a timer does it once a day
	$(BO_BACKUP) run

backups: ## How far back the backups go, and how the trial restores went
	$(BO_BACKUP) list

trial-restore: ## Restore the backup into a container and compare; a timer does it once a week
	$(BO_BACKUP) try

copy: ## The database as it was, in a container beside the lab: make copy AT='2026-12-24 14:02'
	$(BO_BACKUP) copy "$${AT:?says when, for example make copy AT='2026-12-24 14:02'}"

copy-sql: ## SQL*Plus in that copy: make copy-sql ENV=prod
	$(named_env)
	tools/console.sh "$(ENV)" --copy

copy-rows: ## Bring lost rows back from it: make copy-rows ENV=prod TABLE=document_history
	$(named_env)
	$(BO_BACKUP) rows "$(ENV)" "$${TABLE:?says which table, for example make copy-rows ENV=prod TABLE=document_history}"

copy-end: ## Remove the copy
	$(BO_BACKUP) end

restore: ## Replace the whole database with its backup, or with an exported file: FROM=file
	$(BO_BACKUP) restore $${FROM:+--from "$$FROM"}

export: ## An encrypted backup for another disk: make export TO=/media/you/disk
	$(BO_BACKUP) export "$${TO:?says where, for example make export TO=/media/you/disk}"

drill: ## Break something and print what a client reports; DRILL=uploads-hang picks the incident
	$(BO_DRILL) start $(DRILL)

drill-check: ## Is the client served again? Then the drill is over, and its postmortem has a draft
	$(BO_DRILL) check

drill-end: ## Stop the drill: put everything back and say what it was
	$(BO_DRILL) end

drills: ## The incidents by what they look like, and how the last drill of each went
	$(BO_DRILL) list

traffic: ## Payments from both clients, and an operator who decides the large ones; MINUTES=30 ENV=prod
	uv run tools/traffic.py --env $(ENV) --minutes $(or $(MINUTES),30)

screenshots: ## The pictures in docs/images, taken from the running lab; ONLY=problem takes one
	uv run tools/screenshots.py $(ONLY)

down: ## Switch the whole lab off, OKD included; it stays off after a reboot, until make up
	$(PLAYBOOK) playbooks/down.yml

up: ## Switch the lab on again and wait until it answers; from then on it starts at boot
	$(PLAYBOOK) playbooks/up.yml

remove: ## Delete the lab from this desktop, with every payment, backup and password in it; asks first
	tools/remove.sh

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

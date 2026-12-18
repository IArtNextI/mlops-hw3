SHELL := /bin/bash
COMPOSE ?= docker compose
CONFIG ?= baseline
CONCURRENCY ?= 4
RUNS ?= 2
CASES ?= data/cases_eval.jsonl eval_cases/cases_custom.jsonl
# "-dirty" marks a working tree with uncommitted changes; code_version (source hash) identifies it exactly.
export GIT_COMMIT := $(shell git describe --always --dirty 2>/dev/null || echo unknown)
APP_PORT_SHOW := $(or $(shell grep -E '^APP_PORT=' .env 2>/dev/null | cut -d= -f2),8000)
PHOENIX_PORT_SHOW := $(or $(shell grep -E '^PHOENIX_PORT=' .env 2>/dev/null | cut -d= -f2),6006)
SERVICES := postgres vectordb domain-api llm-sim phoenix app

.PHONY: up health seed test eval load down clean switch release-check compare traces demo-doc-update demo-switch logs validate-data env

env: .env
.env:
	./scripts/init-env.sh

## Build and start everything; existing data (volumes) is preserved.
## app, domain-api and llm-sim share one image tag, so it is built once via `app`: parallel builds
## of the same tag fail with "already exists" on Docker's containerd image store.
up: .env
	$(COMPOSE) build app phoenix
	$(COMPOSE) up -d --wait $(SERVICES)
	@echo "app: http://localhost:$(APP_PORT_SHOW)   traces (Phoenix): http://localhost:$(PHOENIX_PORT_SHOW)"

## Check the app and required dependencies; LLM availability is shown separately.
health:
	$(COMPOSE) exec -T app python -m nimbus.healthcheck

## Load supplied data. Idempotent: no duplicates, user tickets/dialogs/memory untouched.
seed:
	$(COMPOSE) run --rm tools python -m nimbus.seed

## Automated tests of the app and failure handling (LLM simulator only, no paid calls).
test: .env
	$(COMPOSE) build test
	$(COMPOSE) run --rm test

## Evaluation with the configured model; results in results/eval/<config>/<run_id>/.
eval:
	$(COMPOSE) run --rm tools python -m nimbus_eval.runner --config $(CONFIG) --runs $(RUNS) --cases $(CASES)

## Load test: CONCURRENCY parallel clients, warm-up + 30 measured requests.
load:
	$(COMPOSE) run --rm tools python -m nimbus_eval.load --config $(CONFIG) --concurrency $(CONCURRENCY)

## Release gate: functional tests + compact scenario suite (access, confirmation, memory, retry).
release-check: test
	$(COMPOSE) run --rm test python -m nimbus_eval.release_check --config $(CONFIG)

## Compare two eval runs against release/criteria.yaml: make compare BASE=<dir> CAND=<dir>
compare:
	$(COMPOSE) run --rm tools python -m nimbus_eval.compare --baseline $(BASE) --candidate $(CAND)

## Switch the deployed config (baseline <-> candidate) with a controlled restart; dialogs are kept.
switch: .env
	@grep -q '^NIMBUS_CONFIG=' .env && sed -i 's/^NIMBUS_CONFIG=.*/NIMBUS_CONFIG=$(CONFIG)/' .env || echo 'NIMBUS_CONFIG=$(CONFIG)' >> .env
	$(COMPOSE) up -d --wait app
	$(COMPOSE) exec -T app python -m nimbus.healthcheck

## Demonstrations (results/...): traces for the report, document update, switch + rollback.
traces:
	$(COMPOSE) run --rm tools python -m nimbus_eval.trace_demos

demo-doc-update:
	$(COMPOSE) run --rm test python -m nimbus_eval.doc_update_demo

demo-switch:
	./scripts/demo_switch_rollback.sh

logs:
	$(COMPOSE) logs --tail=100 -f app

validate-data:
	python3 tools/validate_data.py

## Stop services, keep data.
down:
	$(COMPOSE) down

## Delete this project's containers, network and volumes (DB, vectors, traces). Keeps images, results/ and .env.
clean:
	$(COMPOSE) --profile tools --profile test down -v --remove-orphans

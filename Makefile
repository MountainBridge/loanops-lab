# LoanOps Lab — one entry point for humans, CI and (from M4) the regression agent.
SHELL := /bin/bash
PY ?= python3
ORIG := services/origination-svc
PAY  := services/payments-svc
RUN  := .run

.PHONY: help install test unit unit-py unit-java api e2e up down stack-start stack-stop clean coverage mcp-test agent-test hooks-test eval eval-cases

# OFFLINE=1 builds/runs payments-svc with javac + local jars (tools/payments_offline.sh) instead of Maven,
# for sandboxes that cannot reach Maven Central. Karate still needs Maven.
OFFLINE ?=

help:
	@echo "make install   install Python, UI and e2e deps"
	@echo "make test      unit (py + java) + API (Karate) + e2e (Playwright)"
	@echo "make up/down   docker compose stack"
	@echo "make coverage  story -> suite matrix (tools/coverage_by_story.py --check)"
	@echo "make mcp-test  loanops-mcp smoke test (starts both services)"
	@echo "make agent-test  regression orchestrator dry-run tests (no API key needed)"
	@echo "make hooks-test  PreToolUse/PostToolUse hook tests"
	@echo "make eval      30-case eval in dry-run -> evals/report.md (LIVE=1 to call Claude)"

install:
	$(PY) -m pip install -r $(ORIG)/requirements-dev.txt
	cd loan-ui && npm ci
	cd tests/e2e && npm ci
	cd mcp/loanops-mcp && npm ci && npm run build

test: unit api e2e

unit: unit-py unit-java

unit-py:
	cd $(ORIG) && $(PY) -m pytest -q

unit-java:
ifdef OFFLINE
	tools/payments_offline.sh test
else
	cd $(PAY) && mvn -q -B test
endif

coverage:
	$(PY) tools/coverage_by_story.py --check

mcp-test:
	cd mcp/loanops-mcp && npm run build && npm test

agent-test:
	cd agents/regression-orchestrator && $(PY) -m pytest -q

hooks-test:
	$(PY) -m pytest -q -p no:cacheprovider .claude/hooks

# Dry-run by default (synthetic fixtures, no key). LIVE=1 scores Claude; CASES=E01,P28 limits the set.
eval:
	$(PY) -m pytest -q -p no:cacheprovider evals
	$(PY) evals/run_evals.py $(if $(LIVE),--live) $(if $(CASES),--cases $(CASES))

eval-cases:
	$(PY) evals/make_cases.py

# API and e2e suites need the services running; stack-start launches them locally
# (no Docker needed) and stack-stop kills exactly the PIDs it started.
api: stack-start
	cd tests/api && mvn -q -B test || { $(MAKE) stack-stop; exit 1; }
	$(MAKE) stack-stop

e2e: stack-start
	cd tests/e2e && npx playwright test || { $(MAKE) stack-stop; exit 1; }
	$(MAKE) stack-stop

stack-start:
	@mkdir -p $(RUN)
ifdef OFFLINE
	(exec java -cp "$$(tools/payments_offline.sh classpath)" lab.loanops.payments.PaymentsServer > $(RUN)/payments.log 2>&1) & echo $$! > $(RUN)/payments.pid
else
	cd $(PAY) && mvn -q -B package -DskipTests
	(cd $(PAY) && exec java -cp "target/payments-svc-0.1.0.jar:target/lib/*" lab.loanops.payments.PaymentsServer > ../../$(RUN)/payments.log 2>&1) & echo $$! > $(RUN)/payments.pid
endif
	(cd $(ORIG) && exec $(PY) -m uvicorn app.main:app --port 8000 > ../../$(RUN)/origination.log 2>&1) & echo $$! > $(RUN)/origination.pid
	(cd loan-ui && exec ./node_modules/.bin/vite --port 5173 > ../$(RUN)/ui.log 2>&1) & echo $$! > $(RUN)/ui.pid
	@for u in http://localhost:8000/health http://localhost:8081/health http://localhost:5173/; do \
	  for i in $$(seq 1 30); do curl -sf $$u > /dev/null && break; sleep 1; done; \
	  curl -sf $$u > /dev/null || { echo "not up: $$u"; exit 1; }; done

stack-stop:
	@for f in $(RUN)/*.pid; do [ -f $$f ] && kill $$(cat $$f) 2>/dev/null; rm -f $$f; done; true

up:
	docker compose up --build -d

down:
	docker compose down

clean: stack-stop
	rm -rf $(RUN) $(PAY)/target tests/api/target loan-ui/dist tests/e2e/test-results tests/e2e/playwright-report evidence

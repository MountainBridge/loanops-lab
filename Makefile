# LoanOps Lab — one entry point for humans, CI and (from M4) the regression agent.
SHELL := /bin/bash
PY ?= python3
ORIG := services/origination-svc
PAY  := services/payments-svc
RUN  := .run

.PHONY: help install test unit unit-py unit-java api e2e up down stack-start stack-stop clean

help:
	@echo "make install   install Python, UI and e2e deps"
	@echo "make test      unit (py + java) + API (Karate) + e2e (Playwright)"
	@echo "make up/down   docker compose stack"

install:
	$(PY) -m pip install -r $(ORIG)/requirements-dev.txt
	cd loan-ui && npm ci
	cd tests/e2e && npm ci

test: unit api e2e

unit: unit-py unit-java

unit-py:
	cd $(ORIG) && $(PY) -m pytest -q

unit-java:
	cd $(PAY) && mvn -q -B test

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
	cd $(PAY) && mvn -q -B package -DskipTests
	(cd $(ORIG) && exec $(PY) -m uvicorn app.main:app --port 8000 > ../../$(RUN)/origination.log 2>&1) & echo $$! > $(RUN)/origination.pid
	(cd $(PAY) && exec java -cp "target/payments-svc-0.1.0.jar:target/lib/*" lab.loanops.payments.PaymentsServer > ../../$(RUN)/payments.log 2>&1) & echo $$! > $(RUN)/payments.pid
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
	rm -rf $(RUN) $(PAY)/target tests/api/target loan-ui/dist tests/e2e/test-results tests/e2e/playwright-report

# LoanOps Lab — project memory for Claude Code

General-banking mock loan-operations platform plus an AI regression suite.
**Synthetic data only.** Never add real customer data, real bank names, or code from any employer.

## Layout
- `services/origination-svc` — Python 3.12 FastAPI. Application intake → policy → risk score → decision. Rules live in `app/rules.py` (pure functions).
- `services/payments-svc` — Java 17, JDK HttpServer + Jackson. Payments → double-entry ledger → reconciliation.
- `loan-ui` — React 19 + Vite. Calls origination-svc via `/api` proxy.
- `tests/api` — Karate (Maven). `tests/e2e` — Playwright (TypeScript).
- `docs/stories.md` — story IDs (`@LOAN-xxx`) every test must carry.

## Commands
- `make unit` · `make api` · `make e2e` · `make test` (all) · `make up` (docker compose)

## Rules for agents
- Every new test is tagged with a story ID **and** `@business` or `@technical`.
- A change to `app/rules.py` must come with a unit test in `tests/test_rules.py` and, if customer-visible, a Karate scenario.
- Money in payments-svc is `long` minor units. Never use floating point for money.
- Do not swallow errors: surface them to the caller (HTTP status + message) or fail the test.
- Never commit secrets; never `git push` to `main` (enforced by a hook from M6).

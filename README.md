# LoanOps Lab

A mock **loan-operations platform** (origination → decision → repayments → ledger → reconciliation) with a
regression suite that Claude agents will extend, run and report on.

Everything here is general banking with **synthetic data**. It is a learning and portfolio project, built in
public milestone by milestone, and doubles as hands-on prep for the **Claude Certified Architect – Foundations**
and **AWS Certified Developer – Associate (DVA-C03)** exams.

**New here? Start with [docs/LEARN.md](docs/LEARN.md)** — the loan lifecycle, why each test layer exists, how to read a failure, and an exam-concept map with self-check questions.

## Architecture

```mermaid
flowchart LR
    user([Applicant / ops user]) --> ui[loan-ui<br/>React + Vite]
    ui -- "/api (proxy)" --> orig[origination-svc<br/>Python FastAPI<br/>policy → risk → decision]
    ops([Ops / bank feed]) --> pay[payments-svc<br/>Java 17<br/>payment → ledger → recon]

    subgraph tests [Regression suite]
      unit[pytest + JUnit<br/>decision & ledger rules]
      karate[Karate<br/>API contract @LOAN-xxx]
      pw[Playwright<br/>UI journeys @LOAN-xxx]
    end
    karate --> orig
    karate --> pay
    pw --> ui

    subgraph agents [Coming M3–M6]
      mcp[loanops-mcp server]
      orch[Regression orchestrator<br/>+ subagents]
    end
    orch --> mcp --> orig
    mcp --> pay
    orch -.runs.-> tests
```

| Component | Stack | Port | What it does |
|---|---|---|---|
| `services/origination-svc` | Python 3.12, FastAPI | 8000 | `POST /applications`, `GET /applications/{id}`; policy gates, 0–100 risk score, decision |
| `services/payments-svc` | Java 17, JDK HttpServer, Jackson | 8081 | `POST /payments` (idempotent by reference), `GET /ledger`, `POST /reconciliation` |
| `loan-ui` | React 19, Vite | 5173 (dev) / 4173 (compose) | Submit an application, see the decision, look one up by id |
| `tests/api` | Karate (Maven) | — | API scenarios, tagged by story and `@business` / `@technical` |
| `tests/e2e` | Playwright (TypeScript) | — | UI journeys, same tagging |

### Decision rules (origination-svc)

1. **Policy gates** — any failure → `DECLINED`, no score:
   `POL-01` age ≥ 18 · `POL-02` credit score ≥ 580 · `POL-03` amount 1,000–5,000,000 ·
   `POL-04` term 6–360 months · `POL-05` debt-to-income incl. new EMI ≤ 50%.
2. **Risk score** (0–100, higher = riskier): credit-score band (5/15/30/45) + DTI (>30%: 15, >40%: 25) +
   employment (self-employed 10, unemployed 30) + loan > 3× income (10).
3. **Decision**: ≤ 40 `APPROVED` · 41–70 `REFERRED` · > 70 `DECLINED`.

This is a fixed pipeline on purpose: a predictable sequence is a **workflow**, not an agent.

## Run it

```bash
make install          # Python deps, UI deps, Playwright test runner
make unit             # pytest (decision rules + API) and JUnit (ledger)
make api              # starts the services, runs Karate, stops them
make e2e              # starts the services, runs Playwright, stops them
make test             # all of the above
make coverage         # which stories each suite covers; fails on gaps
make unit-java OFFLINE=1   # JUnit via javac + local jars when Maven Central is unreachable
make e2e OFFLINE=1         # same idea for starting payments-svc

make up               # docker compose: UI on http://localhost:4173
make down
```

Run a single service: `cd services/origination-svc && uvicorn app.main:app --reload`.
Filter tests by tag: `npx playwright test --grep @business`, `mvn test -Dkarate.options="--tags @LOAN-102"`.

## Milestones

M1–M6 serve the Anthropic exam; M7–M12 serve AWS DVA-C03.

| # | What ships | Anthropic domain | DVA-C03 | Status |
|---|---|---|---|---|
| M1 | Repo skeleton: loan-ui, origination-svc, payments-svc, docker-compose, synthetic data, CLAUDE.md per service, `.claude/settings.json` | Claude Code configuration (20%) | 3.1.1 dependencies, 3.1.2 Dockerfiles | ✅ |
| M2 | Karate API + Playwright E2E baseline, story-tagged, business vs technical | — | 3.2.1–3.2.3 tests | ✅ story markers in every suite + `make coverage`; Karate runs in CI only (see below) |
| M3 | `loanops-mcp` server: tools, resources, prompt | Tool design & MCP (18%) | 1.1.5 SDK/API calls | ✅ `mcp/loanops-mcp`, `.mcp.json`, `make mcp-test` |
| M4 | Regression orchestrator + subagents (Agent SDK) | Agentic architecture (27%) | 3.2.5 AI-generated tests | 🟡 scaffold + dry-run path (`agents/regression-orchestrator`) |
| M5 | Scenarios as strict JSON schema → Gherkin; prompt caching | Prompt engineering (20%), context (15%) | — | ✅ strict tool + forced `tool_choice`, pytest/JUnit/Karate renderers, cached app-context prefix, token log, context-budget guard |
| M6 | PreToolUse hooks, evidence-pack skill, 30-case eval | Claude Code workflows, reliability | 2.3.4–2.3.5 agent security | ⬜ |
| M7 | Terraform: VPC, IAM roles, ECR | — | 2.1.6–2.1.7, 3.1.2 | ⬜ |
| M8 | ECS Fargate behind an ALB; rolling + blue/green | — | 3.3.2, 3.3.6–3.3.7 | ⬜ |
| M9 | API Gateway → Lambda → DynamoDB; SQS/SNS + DLQ; EventBridge recon | — | 1.1–1.3, 4.3.3 | ⬜ |
| M10 | Cognito, Secrets Manager, KMS, presigned S3 evidence | Guardrails | 2.1–2.2 | ⬜ |
| M11 | CodePipeline with a post-deploy regression-agent stage | Headless Claude Code in CI | 3.3.4–3.3.5, 3.3.9 | ⬜ |
| M12 | JSON logs, `DecisionLatency` metric, X-Ray, alarms | Reliability | 4.1–4.3 | ⬜ |

## AI regression agent (coming in M3–M5)

The point of the suite above is to be a **baseline the agents extend**:

- **M3 — `loanops-mcp`** (TypeScript MCP SDK): tools `submit_application`, `get_decision`, `post_payment`,
  `run_recon`; resources `schema://loan`, `policy://rules`; a `triage-failure` prompt. Errors come back as
  `isError` results, never swallowed.
- **M4 — Regression orchestrator** (Claude Agent SDK): reads a PR diff, works out which stories it touches, and
  delegates to subagents — `context-reader` (read-only), `scenario-writer`, `test-runner` (Bash: `make api`,
  `make e2e`), `pr-raiser`, `evidence-packer` — with isolated context, restricted tools, and depth/budget caps.
- **M5 — Structured output**: scenarios produced as strict JSON schema and rendered to Gherkin; the
  app-context block is prompt-cached.

Rule changes in `services/origination-svc/app/rules.py` are the agent's main input; story IDs in
[`docs/stories.md`](docs/stories.md) are how it reports coverage.

## Repo conventions

- Every test carries a story tag (`@LOAN-xxx`) and `@business` or `@technical`.
- Money in payments-svc is `long` minor units; no floating point.
- No real customer data, no real institution names, no proprietary code.

## Known gaps

- **payments-svc uses the JDK HttpServer, not Spring Boot.** The build sandbox could not reach Maven Central.
  The domain (`Ledger.java`) is framework-free, so moving the HTTP layer to Spring later is mechanical.
- **Karate has not been run yet** for the same reason; it runs in CI (`make api`).
- Storage is in memory; DynamoDB arrives in M9.
- The regression orchestrator has only been run in `--dry-run` (fixtures). Live mode needs `ANTHROPIC_API_KEY`.
- The orchestrator renders and runs pytest only; Karate/Gherkin rendering is M5. LOAN-203 has no Karate scenario
  (covered by JUnit + the MCP smoke test).

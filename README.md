# LoanOps Lab

A mock **loan-operations platform** (origination → decision → repayments → ledger → reconciliation) with a
regression suite that Claude agents will extend, run and report on.

It is a reference solution for one question: when a rule changes in a regulated app, how do you prove nothing else
broke? It covers the full stack: React UI, Python and Java services, an MCP server, Claude agents, and the evals and
guardrails around them.

Everything here is general banking with **synthetic data**. It is a portfolio project, built in public milestone by
milestone. What has and hasn't been run live is listed under [Known gaps](#known-gaps).

**Want the reasoning? Read [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md)** — the problem, the design decisions, what was turned down and where to find the proof.

**Preparing for an interview? Read [docs/INTERVIEW.md](docs/INTERVIEW.md)** — the same problem as a system design answer: corner cases, trade-offs, sources and the video that explains each part.

**New here? Start with [docs/LEARN.md](docs/LEARN.md)** — the loan lifecycle, why each test layer exists, how to read a failure, and a concept map with self-check questions.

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

M1–M6 build the platform and its AI regression agents; M7–M12 take it to AWS (planned).

| # | What ships | AI engineering | Cloud and delivery | Status |
|---|---|---|---|---|
| M1 | Repo skeleton: loan-ui, origination-svc, payments-svc, docker-compose, synthetic data, CLAUDE.md per service, `.claude/settings.json` | Claude Code configuration | dependencies, Dockerfiles | ✅ |
| M2 | Karate API + Playwright E2E baseline, story-tagged, business vs technical | — | automated tests | ✅ story markers in every suite + `make coverage`; Karate runs in CI only (see below) |
| M3 | `loanops-mcp` server: tools, resources, prompt | Tool design & MCP | service API calls | ✅ `mcp/loanops-mcp`, `.mcp.json`, `make mcp-test` |
| M4 | Regression orchestrator + subagents (Agent SDK) | Agentic architecture | AI-generated tests | 🟡 scaffold + dry-run path (`agents/regression-orchestrator`) |
| M5 | Scenarios as strict JSON schema → Gherkin; prompt caching | Prompt engineering, context | — | ✅ strict tool + forced `tool_choice`, pytest/JUnit/Karate renderers, cached app-context prefix, token log, context-budget guard |
| M6 | PreToolUse hooks, evidence-pack skill, 30-case eval | Claude Code workflows, reliability | agent security | ✅ write guard + git-push guard + redacted tool-call log, `evidence-pack` skill, pr-raiser (dry-run, no GitHub), `make eval` |
| M7 | Terraform: VPC, IAM roles, ECR | — | infrastructure as code, IAM | ⬜ |
| M8 | ECS Fargate behind an ALB; rolling + blue/green | — | containers, safe deployments | ⬜ |
| M9 | API Gateway → Lambda → DynamoDB; SQS/SNS + DLQ; EventBridge recon | — | serverless, messaging, NoSQL | ⬜ |
| M10 | Cognito, Secrets Manager, KMS, presigned S3 evidence | Guardrails | authentication, encryption, secrets | ⬜ |
| M11 | CodePipeline with a post-deploy regression-agent stage | Headless Claude Code in CI | CI/CD | ⬜ |
| M12 | JSON logs, `DecisionLatency` metric, X-Ray, alarms | Reliability | observability | ⬜ |

## AI regression agent

The point of the suite above is to be a **baseline the agents extend**:

- **M3 — `loanops-mcp`** (TypeScript MCP SDK): tools `submit_application`, `get_decision`, `post_payment`,
  `run_recon`; resources `schema://loan`, `policy://rules`; a `triage-failure` prompt. Errors come back as
  `isError` results, never swallowed.
- **M4 — Regression orchestrator** (Claude Agent SDK): reads a PR diff, works out which stories it touches, and
  delegates to subagents — `context-reader` (read-only), `scenario-writer`, `evidence-packer`, `pr-raiser` —
  with isolated context, restricted tools, and depth/budget caps. Step order is code (a workflow).
- **M5 — Structured output + context**: the scenario-writer answers through a **strict tool** forced with
  `tool_choice`; the stable app-context block (policy + ledger source, schema, stories, personas, few-shot) is a
  **prompt-cached** prefix; scenarios render to pytest, JUnit and **Karate Gherkin**; every run logs tokens
  (input / cache write / cache read / output) and trims the model's view of a large diff to a budget, with reasons.
- **M6 — Guardrails + evals**: a PreToolUse hook lets agents write only under test folders, another blocks
  `git push` to main and force pushes, a PostToolUse hook writes a redacted audit log to `evidence/tool-calls/`;
  the `evidence-pack` skill; pr-raiser writes a PR proposal to the evidence pack and never calls GitHub.

### Eval (30 known rule changes)

`make eval` runs the full pipeline on 30 cases (credit floor, DTI cap, amount and term limits, age, risk bands,
risk points, payment limits, idempotency, reconciliation) and writes [`evals/report.md`](evals/report.md).
Latest dry-run:

| story recall | scenario recall | schema valid (1st try / final) | generated-test pass rate |
|---|---|---|---|
| 0.977 | 0.952 | 0.90 / 0.967 | 0.990 |

**Dry-run scores grade synthetic fixtures, not Claude.** The diffs are real and really applied and tested, but the
subagent replies come from `evals/make_cases.py`, some deliberately flawed so the grader has misses to catch.
They prove the pipeline and grader work. `make eval LIVE=1` (API key) scores the model.

Rule changes in `services/origination-svc/app/rules.py` and `Ledger.java` are the agent's main input; story IDs in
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
- The regression orchestrator and the eval have only been run in dry-run (fixtures). Live mode (Agent SDK +
  Messages API with strict tools and caching) is unit-tested with a fake client but needs `ANTHROPIC_API_KEY` to run.
- Generated Karate features are syntax-checked (Gherkin parser) but not executed by the pipeline; generated
  pytest and JUnit are. LOAN-203 has no hand-written Karate scenario (JUnit + MCP smoke cover it).
- In the build sandbox, generated JUnit runs via the offline javac runner; the Maven runner (used in CI) is untested here.
- The eval found that DTI-cap, max-amount, max-term and refer-band changes break **no** existing test: those boundaries are
  only pinned by the agent's generated tests. Worth adding hand-written boundary tests.

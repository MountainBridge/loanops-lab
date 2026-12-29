# LEARN — LoanOps Lab, explained

**In one minute.** A loan has two halves. *Origination* decides whether to lend (application → policy → risk
score → decision). *Servicing* handles the money afterwards (payment → ledger → reconciliation). Regression
testing proves that a change to either half didn't break what already worked. This repo tests at four layers
(unit, API, UI, agent-generated), each catching a different kind of mistake. The last section of this guide
maps every Claude Architect exam term (tool, agent, subagent, MCP, skill, hook…) to a real file here.
Section 6 explains the M5/M6 reliability pieces (structured output, caching, hooks, skills, evals).
There are 15 self-check questions at the end.

Contents: [1. Origination](#1-origination-should-we-lend) · [2. Servicing](#2-servicing-where-did-the-money-go) ·
[3. Why each test layer exists](#3-why-each-test-layer-exists) · [4. Reading a failure](#4-how-to-read-a-test-failure) ·
[5. Exam concept map](#5-exam-concept-map-one-real-example-each) ·
[6. M5/M6: structured output, caching, hooks, skills, evals](#6-m5m6-structured-output-caching-hooks-skills-evals) ·
[7. Self-check](#7-self-check-15-questions)

---

## 1. Origination: "should we lend?"

```mermaid
flowchart LR
    A[Application<br/>applicant + loan] --> P{Policy gates<br/>POL-01..05}
    P -- any gate fails --> D1[DECLINED<br/>risk_score = null]
    P -- all pass --> R[Risk score 0-100<br/>higher = riskier]
    R -- "≤ 40" --> AP[APPROVED]
    R -- "41-70" --> RF[REFERRED<br/>to an underwriter]
    R -- "> 70" --> D2[DECLINED]
```

**Policy gates are hard rules** — yes/no, no judgement. Fail one and you're declined without being scored.
Think of them as eligibility: age ≥ 18 (POL-01), credit score ≥ 580 (POL-02), amount 1,000–5,000,000 (POL-03),
term 6–360 months (POL-04), and debt-to-income ≤ 50% (POL-05).

**DTI (debt-to-income)** = (existing monthly debt + the new loan's monthly instalment) ÷ monthly income.
The new instalment is the **EMI** (equated monthly instalment), from the standard amortisation formula.

**Risk score is soft** — points add up: weak credit score, high DTI, unstable employment, a loan large relative
to income. Then the score falls into a **band**. The middle band goes to a human (an underwriter), which is
how real lenders keep automation for the clear cases and people for the grey ones.

Worked examples (the four personas in `data/synthetic/applicants.json`, every number from `app/rules.py`):

| Persona | What happens | Outcome |
|---|---|---|
| clean-salaried | income 1.8M/yr = 150,000/mo; EMI on 500,000 over 36 mo = 16,134; DTI = (10,000 + 16,134) / 150,000 = 17%. Score: credit 780 → 5 | **APPROVED** (5) |
| stretched-self-employed | DTI 37% (+15), credit 660 (+30), self-employed (+10) | **REFERRED** (55) |
| unemployed-thin-file | policy passes, but credit 600 (+45) + unemployed (+30) | **DECLINED** (75) |
| under-age | age 17 fails POL-01 → stops before scoring | **DECLINED** (null) |

The pipeline is a fixed sequence in plain code — a **workflow**, not an agent. Use an agent only when the
next step depends on what you find; here it never does.

Where it lives: `services/origination-svc/app/rules.py` (pure functions), `app/main.py` (HTTP: `POST /applications`,
`GET /applications/{id}`).

## 2. Servicing: "where did the money go?"

```mermaid
sequenceDiagram
    participant Bank as Bank feed / ops
    participant Pay as payments-svc
    participant L as Ledger
    Bank->>Pay: POST /payments {loanId, amountMinor, reference}
    Pay->>L: DEBIT CASH 1,500,000 · CREDIT LOAN_RECEIVABLE 1,500,000
    Pay-->>Bank: 201 Created
    Bank->>Pay: same reference again (network retry)
    Pay-->>Bank: 200 OK, original payment (no double-booking)
    Bank->>Pay: same reference, different amount
    Pay-->>Bank: 409 Conflict
    Note over Bank,L: end of day
    Bank->>Pay: POST /reconciliation {statement lines}
    Pay-->>Bank: MATCHED or BREAKS_FOUND
```

- **Double entry.** Every payment writes two equal and opposite lines: cash goes up (DEBIT CASH), what the
  borrower owes goes down (CREDIT LOAN_RECEIVABLE). Total debits always equal total credits — the *trial
  balance*. If they ever don't, something is badly wrong.
- **Minor units.** 15,000.00 is stored as `1500000` (paise/cents) in a `long`. Floating point can't represent
  0.10 exactly; with money, rounding errors become real losses. Never use `double` for money.
- **Idempotency.** Payment systems retry. The bank's `reference` (e.g. a UTR) is the idempotency key: the same
  request twice must book once. Same key with different details is a conflict, not a silent overwrite.
- **Reconciliation** compares our ledger with the bank's statement. Three kinds of *break*:

| Break | Meaning | Typical cause |
|---|---|---|
| missingInLedger | bank says money arrived, we never booked it | dropped message, failed consumer |
| missingInStatement | we booked money the bank doesn't show | duplicate/fake booking, timing (next day) |
| amountMismatch | both sides have it, amounts differ | manual keying error, fees, partial payment |

Where it lives: `services/payments-svc/.../Ledger.java` (rules), `PaymentsServer.java` (HTTP only).

## 3. Why each test layer exists

```mermaid
flowchart TB
    U["Unit — pytest, JUnit<br/>milliseconds · exact rule maths"] --> A["API — Karate<br/>seconds · HTTP contract, status codes, JSON shape"]
    A --> E["E2E — Playwright<br/>seconds-minutes · what a person sees in the browser"]
    E --> M["MCP smoke — node:test<br/>the same services, driven the way an agent drives them"]
    M --> G["Agent-generated — orchestrator<br/>new scenarios for THIS change, run against the patched code"]
```

| Layer | Catches | Can't catch | Example here |
|---|---|---|---|
| **Unit** | wrong maths, wrong boundary (`<` vs `<=`), wrong band | wiring: a rule correct but never called, a field renamed in JSON | `test_policy_boundaries_are_inclusive` |
| **API (Karate)** | contract breaks: status codes (201/404/409/422), field names, null vs missing | anything the UI does with the response | `applications.feature` `@LOAN-106` 404/422 |
| **E2E (Playwright)** | the user's journey: form → decision on screen; errors shown, not a blank page | why it broke (it only sees the screen) | `unknown id surfaces a 404` |
| **MCP smoke** | the agent's interface: tool schemas, `isError` on failure, resources reflect the real rules | UI issues | `smoke.test.ts` |
| **Agent-generated** | the *new* behaviour a PR introduces, plus old tests that encode the old rule | a wrong expectation if the model misreads the policy (so a human reviews scenarios) | `fixtures/min-credit-score-600` |

Rule of thumb: **prove each fact at the cheapest layer that can see it**, then add one test per higher
layer to prove the wiring. That's why there are 21 pytest tests but only 4 Playwright tests.

**Business vs technical tags.** `@business` = a product owner cares (outcome, money). `@technical` = plumbing
(lookups, error codes). In a release meeting, a red `@business` test is a stop; a red `@technical` test needs a look.

**Story tags** connect tests to requirements. `make coverage` prints the story × suite matrix and fails if a
story has no test or `docs/stories.md` is stale — this is how you answer "is LOAN-203 tested?" in one command.

## 4. How to read a test failure

Real output from the orchestrator dry-run (`MIN_CREDIT_SCORE` raised 580 → 600):

```
tests/test_rules.py:69: AssertionError
>       assert rules.policy_check(edge) == []
E       AssertionError: assert ['POL-02_MIN_CREDIT_SCORE'] == []
FAILED tests/test_rules.py::test_policy_boundaries_are_inclusive
```

Read it in this order:

1. **Which test, which story?** `test_policy_boundaries_are_inclusive` → `@story("LOAN-102")`, `@business`.
2. **Expected vs actual.** The right side (`[]`) is what the test expected; the left is what the code returned.
   The code now says 580 fails POL-02.
3. **What changed?** The diff moved the boundary to 600. So the *code* is doing what the PR asked.
4. **Classify** (the `triage-failure` MCP prompt uses the same four buckets):
   - **PRODUCT_BUG** — code disagrees with the policy → fix the code.
   - **TEST_BUG** — test encodes an old/wrong expectation → fix the test. ← *this one*
   - **ENVIRONMENT** — service down, timeout, 5xx → rerun after fixing the env; not a code verdict.
   - **DATA** — fixture/persona wrong → fix the data.
5. **Decide.** The PR must update this test to 600 in the same change. Until then: HOLD.

Where to look for more: pytest prints the assertion; Karate writes `tests/api/target/karate-reports`;
Playwright keeps a trace + screenshot on failure (`npx playwright show-trace test-results/.../trace.zip`);
service logs are in `.run/*.log`; the orchestrator writes everything to `evidence/<run>/summary.md`.

A green run can lie. While building M4, `git apply` ran inside the repo, silently skipped the patch, and every
test passed against the *unchanged* code. The fix: check that the patch really applied ("Applied patch" in
the log) and fail loudly otherwise. **Always prove the thing under test actually changed.**

## 5. Exam concept map: one real example each

```mermaid
flowchart LR
    CC[Claude Code<br/>MCP client] -- stdio --> S[loanops-mcp<br/>MCP server]
    T[smoke.test.ts<br/>MCP client] -- stdio --> S
    S -- tools --> O[origination-svc]
    S -- tools --> P[payments-svc]
    S -. "resource policy://rules" .-> R[rules.py]
    Orch[orchestrator pipeline] --> CR[context-reader subagent]
    Orch --> SW[scenario-writer subagent] -. reads .-> S
    Orch --> EP[evidence-packer subagent]
    H[PreToolUse hook] -. blocks .-> CC
```

| Concept | Plain meaning | In this repo |
|---|---|---|
| **Tool** | One action the model can call, with a name, description and input schema. | `post_payment` in `mcp/loanops-mcp/src/server.ts` (built-ins too: `Read`, `Bash`) |
| **Task** | A unit of work handed to someone else. In Claude Code the tool that hands it to a subagent was called *Task* (now *Agent*). | `agentic_options()` in `orchestrator/backends.py` gives the orchestrator the `Agent` tool |
| **Workflow** | Fixed steps in code; the model fills in steps, code decides the order. | `run_pipeline()` in `orchestrator/pipeline.py`; `rules.decide()` |
| **Agent** | A model in a loop choosing its next tool call until done. | the model-driven orchestrator from `agentic_options()` |
| **Subagent** | An agent the orchestrator delegates to: own system prompt, own tools, **fresh context**. | `CONTEXT_READER` in `orchestrator/agents.py` (Read/Grep/Glob only) |
| **MCP server** | A process exposing tools/resources/prompts over a standard protocol, reusable by any client. | `mcp/loanops-mcp` (stdio) |
| **MCP client** | The side that connects to a server and calls it. | Claude Code via `.mcp.json`; the SDK `Client` in `test/smoke.test.ts` |
| **Resource** | Read-only context addressed by URI; the app/user attaches it. | `policy://rules` (parsed live from `rules.py`) |
| **Prompt (MCP)** | A reusable template the *user* invokes. | `triage-failure` |
| **Skill** | Packaged know-how (a `SKILL.md`) loaded only when relevant. A procedure, not a new action. | `.claude/skills/story-coverage/SKILL.md` |
| **Hook** | Code that runs on an event and can *block*. A guarantee, not a request. | `.claude/hooks/guard_git_push.py` (PreToolUse on Bash, registered in `.claude/settings.json`) |
| **CLAUDE.md** | Project memory loaded every session; root + per directory. | `CLAUDE.md`, `services/*/CLAUDE.md`, `mcp/loanops-mcp/CLAUDE.md` |
| **Permissions** | allow / ask / deny lists for tools. | `.claude/settings.json`: read-only MCP tools allowed, state-changing ones ask, `git push` denied |
| **Structured output** | The model returns JSON matching a schema; code validates it. | `schemas/scenarios.schema.json` + `ask()` with one corrective retry |
| **Error result** | A tool reports failure as data (`isError: true`) the model can reason about. | `fail()` in `server.ts`: category + retryable |
| **Guardrail in code** | Enforce rules in code, not in prompt text. | MERGE → HOLD override in `pipeline.py` when any test failed |

Decision rules worth memorising:
- Same capability for many apps/hosts → **MCP server**. One app only → plain **tool**.
- Need know-how, not a new action → **skill**. Need a guarantee → **hook**.
- Steps known in advance → **workflow**. Next step depends on findings → **agent**.
- Subagents don't share memory: **put the facts in the handoff** (see `test_handoffs_pass_context_explicitly`).
- Give each subagent the **fewest tools** it needs; don't give subagents the Agent tool unless you want depth > 1.

## 6. M5/M6: structured output, caching, hooks, skills, evals

```mermaid
flowchart LR
    D[PR diff] --> B[budget guard<br/>trim + log] --> CR[context-reader]
    CR --> SW["scenario-writer<br/>cached prefix + strict tool"]
    SW --> R[render: pytest · JUnit · Karate]
    R --> T[run on patched scratch copy]
    T --> EP[evidence-packer] --> G{code guardrail} --> PR[pr-raiser<br/>writes evidence/pr/ only]
    H1[PreToolUse: guard_writes<br/>guard_git_push] -. blocks .-> SW
    H2[PostToolUse: log_tool_call] -. audit .-> EV[(evidence/)]
    E[make eval: 30 cases] --> D
```

| Idea | Plain meaning | Where |
|---|---|---|
| **Structured output (strict tool)** | Give the model one tool whose input schema *is* the answer, set `"strict": true` so the API constrains the input to the schema, and force it with `tool_choice: {"type": "tool", ...}` so the only possible reply is that call. Strict mode supports a subset of JSON Schema (no `minimum`/`maximum`/`oneOf`; `maxLength` not enforced), so we send a relaxed copy and **still validate the full schema in code**. | `orchestrator/backends.py` (`messages_request`), `orchestrator/strict.py`, `schemas/scenarios.schema.json` |
| **Output contract + few-shot** | Say exactly what a valid answer looks like (rules, IDs, what not to add), and show 2 worked examples for a *different* rule so the model learns the format without being handed the answer. XML tags keep sections apart. | `orchestrator/prompts.py` (`INSTRUCTIONS`, `FEW_SHOT`) |
| **Prompt caching** | Put everything stable (instructions, policy + ledger source, schema, stories, personas) first and mark the end with `cache_control: {"type": "ephemeral"}`. The first call *writes* the cache (1.25× input price); calls in the next 5 minutes with the byte-identical prefix *read* it (0.05× on Sonnet 5.6). Anything per-run goes after the breakpoint. Order is tools → system → messages. | `prompts.app_context()`, `tokens.json` in every evidence pack (dry-run numbers labelled `fixture`) |
| **Context budget** | Context is a budget. The guard keeps rule files first, drops lockfiles/docs first, and logs every cut; only the model's *view* is trimmed, the full diff is still applied and tested. | `orchestrator/budget.py`, `budget.json` |
| **Hook** | Code the harness runs on an event; it can deny a tool call whatever the model "wants". `guard_writes.py` (PreToolUse) lets agent sessions write only under test folders; `guard_git_push.py` blocks push to main and force pushes; `log_tool_call.py` (PostToolUse) appends a redacted line per tool call. | `.claude/hooks/`, registered in `.claude/settings.json`, tested by `make hooks-test` |
| **Skill** | A folder with `SKILL.md`: a procedure Claude loads only when the description matches the task. It adds know-how, not permissions. | `.claude/skills/evidence-pack/SKILL.md` |
| **Eval** | A fixed set of inputs with known right answers, a grader, and thresholds, run on every change, so "the agent got better/worse" is a number, not a feeling. | `evals/cases/*.json`, `evals/run_evals.py`, `evals/report.md`, `make eval` |

Three things worth remembering:
- **Two layers of validation.** The API guarantees the *shape* (strict tool). Code guarantees *meaning*: ranges,
  story IDs that exist, personas that exist, a branch that isn't `main`. A wrong answer in the right shape is still
  wrong, which is why the eval also runs the generated tests.
- **The cache only hits on an identical prefix.** Put a timestamp or the run ID in the app-context block and the
  hit ratio drops to zero. `test_app_context_is_stable_and_complete` guards this.
- **Read eval scores with their source.** Dry-run scores grade synthetic fixtures (they prove the pipeline and grader);
  only `make eval LIVE=1` scores Claude. The same honesty rule applies to `tokens.json` (`fixture` / `estimate` / `live`).

## 7. Self-check (15 questions)

<details><summary>1. An applicant aged 30, credit score 560, is asking for a small loan. What's the outcome and risk score?</summary>

DECLINED with `risk_score: null`. POL-02 (credit score ≥ 580) fails, and any policy failure stops before scoring.
</details>

<details><summary>2. Why is the stretched-self-employed persona REFERRED and not DECLINED?</summary>

Its score is 55 (credit 650–699 = 30, DTI 30–40% = 15, self-employed = 10). 41–70 is the referral band, so an underwriter decides.
</details>

<details><summary>3. The bank resends a payment with the same reference and amount. What should happen, and why?</summary>

200 OK with the original payment and no new ledger entries. The reference is the idempotency key; retries must not double-book.
</details>

<details><summary>4. Reconciliation shows a reference in missingInStatement. What does that mean?</summary>

We booked a payment the bank statement doesn't show. It could be a duplicate or fake booking, or just timing (it'll appear tomorrow). Investigate before closing the day.
</details>

<details><summary>5. A rule boundary changed from `<` to `<=`. Which test layer should catch it first, and why?</summary>

Unit tests (pytest). They're fastest and test the exact value at the boundary. API/UI layers only need one test each to prove the wiring.
</details>

<details><summary>6. A Playwright test fails with "service unreachable". Product bug, test bug, environment or data?</summary>

ENVIRONMENT. The code was never exercised, so this says nothing about correctness. Fix the environment and rerun.
</details>

<details><summary>7. Why is `policy://rules` a resource but `get_decision` a tool?</summary>

`policy://rules` is the same read-only document every time, so it's context the app attaches. With `get_decision`, the model picks an id at run time and makes an action call, so it's a tool.
</details>

<details><summary>8. The scenario-writer subagent returns text that isn't valid JSON. What does the orchestrator do?</summary>

It sends the same handoff again with the exact validation errors in `<previous_output_errors>`, once. If the second answer is still invalid, it raises `PipelineError`. It never guesses or swallows the error.
</details>

<details><summary>9. You want to make sure no agent ever runs `git push origin main`. Prompt instruction, skill, or hook?</summary>

Hook (PreToolUse, deny), like `guard_git_push.py`. Prompts and skills are guidance the model can ignore; a hook is enforced by the harness.
</details>

<details><summary>10. The evidence-packer says MERGE but one test failed. What happens and why is it done that way?</summary>

Code in `pipeline.py` overrides it to HOLD and adds a guardrail note. Safety-critical rules are enforced in code, not trusted to model output.
</details>

<details><summary>11. The scenario schema says credit_score has minimum 300 and maximum 900, but strict tool use rejects <code>minimum</code>/<code>maximum</code>. How does this repo keep the rule?</summary>

`strict.py` moves those keywords into the field's `description` for the copy sent to the API (so the model still reads them), and `pipeline.ask()` validates the output against the FULL schema. A score of 950 passes the API's grammar but is rejected in code and retried once.
</details>

<details><summary>12. You add the current run ID to <code>app_context()</code> "for traceability". What happens to cost, and why?</summary>

The cache stops hitting: the prefix is different on every run, so every call pays a cache write (1.25×) instead of a read (0.05×). Per-run data belongs after the breakpoint, in the user message.
</details>

<details><summary>13. An agent session tries <code>Edit services/origination-svc/app/rules.py</code>. What stops it, and what does the model see?</summary>

`guard_writes.py`, a PreToolUse hook active when `LOANOPS_AGENT=1`, returns `permissionDecision: deny` with a reason ("agents may only write under tests/ ..."). The edit never runs and the model gets the reason as the tool result.
</details>

<details><summary>14. Skill or hook: "always include tokens.json and quote failing tests exactly when reporting a regression run"?</summary>

Skill (`evidence-pack`): it's a procedure for producing a good report. If it had to be guaranteed (e.g. "never report MERGE when a test failed"), it would go in code or a hook, as the pipeline's guardrail does.
</details>

<details><summary>15. <code>make eval</code> shows scenario recall 0.95 in dry-run. Can you say "Claude finds 95% of boundary scenarios"?</summary>

No. Dry-run replies are synthetic fixtures (some deliberately flawed), so 0.95 says the pipeline and grader catch misses correctly. Only `make eval LIVE=1` measures Claude, and its report says "Mode: live".
</details>

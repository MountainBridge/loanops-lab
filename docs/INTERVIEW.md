# LoanOps, answered like a system design interview

The problem, the corner cases, the design, the reasons and the sources, in the order you would say them out loud.
The code is in this repo. The short explanations are on STOK.EED
([YouTube](https://www.youtube.com/@Stokeed), [Instagram](https://www.instagram.com/stok.eed/)).

For the full list of design decisions, read [WALKTHROUGH.md](WALKTHROUGH.md). To learn the domain, read
[LEARN.md](LEARN.md).

## 1. The question

> "AI now writes code for a loan platform. A rule changes. How do you prove nothing else broke?"

**Say first:** "Before I design anything, I want to know what the system decides, what happens to the money, and which
mistakes cost the most."

## 2. Questions to ask before designing

| Ask | Answer in this repo |
|---|---|
| What does the system decide? | Approve, refer to a person, or decline |
| Must the answer be explainable? | Yes. Every decline carries a policy code, every score carries its reasons |
| What is the worst mistake? | Approving a loan that should be declined, or booking a payment twice |
| Who makes the release decision? | A person. The system only recommends |
| What is out of scope? | Real customer data, real bank policy, and cloud deployment (planned, not built) |

## 3. The design in one minute

1. **Fixed rules are plain code.** Five policy gates, then a 0–100 risk score, then a decision.
2. **Money is a double entry.** Two equal entries per payment, in whole minor units, checked against the bank statement.
3. **AI is used only for judgement.** Reading a change, imagining edge cases and writing the summary. The order of
   steps is code.
4. **Code has the last word.** If any test fails, MERGE becomes HOLD, whatever the model wrote.

## 4. Corner cases

Lending and single-server payment results come from running the code. The rest come from reading it.

### Lending rules (`services/origination-svc/app/rules.py`)

| Corner case | What happens | Why |
|---|---|---|
| Credit score 579 or 580 | 579 is declined, 580 goes on to scoring | The limit is inclusive, so test both sides |
| Term 360 or 361 months | 360 is allowed, 361 is declined | Same: both sides of every limit |
| Income is zero | Declined on debt-to-income, no crash | The ratio is treated as infinite instead of dividing by zero |
| Two rules fail together | Both policy codes are returned | The applicant should not find problems one at a time |
| Debt-to-income is just over 50% | Declined, but the ratio is shown as `0.5` | **Open gap.** The decision uses the exact value and the screen shows a rounded one, so it looks wrong to a reader |

### Payments (`Ledger.java`)

| Corner case | What happens | Why |
|---|---|---|
| Same payment sent twice | The original is returned, still two entries | The reference is the idempotency key |
| Same reference, different amount or loan | 409 conflict | It is a different payment wearing an old reference |
| Same line appears twice on the bank statement | Reported as `MATCHED` | **Open gap.** Reconciliation does not notice the repeat. It should report a break |
| Two servers receive the same payment | Not protected | **Known limit.** The ledger is in memory on one server. A shared store with a conditional write is planned |

### AI pipeline (`agents/regression-orchestrator`)

| Corner case | What happens | Why |
|---|---|---|
| The model replies with prose, not data | One retry with the exact errors, then a loud failure | A silent bad answer is worse than a stop |
| The model invents a story ID | Rejected | IDs are checked against [stories.md](stories.md) |
| The change is too big for the context | Trimmed by priority, every cut logged | The full change is still applied and tested |
| The model says MERGE but a test failed | Changed to HOLD | The release rule is code, not a prompt |

## 5. Choices, and what was turned down

| Choice | Turned down | Reason | Source |
|---|---|---|---|
| Fixed workflow with AI steps | One free-running agent | The steps are known, so predictability, cost and audit matter more than flexibility | [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) |
| Idempotency key on payments | Comparing amount and time to guess duplicates | Two real payments can look the same | [Stripe: idempotent requests](https://docs.stripe.com/api/idempotent_requests) |
| Tool failures returned as results the model can read | Throwing a protocol error | The model can only correct a mistake it can see | [MCP: tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) |
| Hooks that block risky commands | Only asking nicely in `CLAUDE.md` | Instructions guide, they do not guarantee | [Hooks](https://code.claude.com/docs/en/hooks), [permissions](https://code.claude.com/docs/en/permissions) |
| Small agents with few tools | One agent with every tool | Less access and a shorter context | `orchestrator/agents.py` |

## 6. Follow-ups an interviewer may ask

**"Why not let an agent do everything?"** Because the steps never change. I use a model where judgement is needed and
code where the answer must be exact.

**"All tests passed. Are you safe?"** No. Changing the debt-to-income cap from 50% to 45% breaks no existing test. A green
run only covers what someone thought to test, so the pipeline writes tests on both sides of the changed limit.

**"How do you know the AI's tests are good?"** 30 known rule changes with expected answers and pass marks. So far they
have run on prepared sample replies, so the scores prove the pipeline and the grader, not the model.

**"How would you scale payments?"** Move the reference check into a shared store as a conditional write, so two servers
cannot both win.

**"What would you fix first?"** The two open gaps above, each with a failing test before the fix.

## 7. The 60-second answer

> "I would separate what must be exact from what needs judgement. Lending rules and the ledger are plain code, with
> tests on both sides of every limit. When a rule changes, a fixed pipeline asks a model to read the change and suggest
> edge cases, turns them into tests, and runs them with the existing suite. Code checks every model answer, and any
> failed test means hold. A person makes the release decision, with the evidence in front of them."

## 8. Video to code

**Start here: how AI agents work.** Six Shorts, with code in
[agent-from-zero](https://github.com/MountainBridge/agent-from-zero): model, tool, loop, MCP, skills, SDK.

**Then the loan problem:**

| # | Question | Code | Video |
|---|---|---|---|
| 1 | AI writes code for a bank. How do you know nothing broke? | [README](../README.md) | On Instagram |
| 2 | What does a loan app actually do? | `rules.py`, `Ledger.java` | Next |
| 3 | One number changed. What do you test? | `rules.py`, `test_rules.py` | On Instagram |
| 4 | Pay tapped once, sent twice. What happens? | `Ledger.java` | On Instagram |
| 5 | Every test passed. Why was a rule still unprotected? | `evals/report.md` | Planned |
| 6 | Do you really need an agent? | `orchestrator/pipeline.py` | Planned |
| 7 | One big agent, or small specialists? | `orchestrator/agents.py` | Planned |
| 8 | Tool, skill or MCP server? | `mcp/loanops-mcp`, `.claude/skills` | Planned |
| 9 | Your second agent knows nothing. How do you hand over? | `orchestrator/prompts.py` | Planned |
| 10 | The AI wrote a paragraph. Your code needed data | `ask()` in `pipeline.py` | Planned |
| 11 | The tool failed. What should the AI be told? | `fail()` in `mcp/loanops-mcp/src/server.ts` | Planned |
| 12 | Why pay for the same context twice? | `orchestrator/budget.py`, `orchestrator/prompts.py` | Planned |
| 13 | Guidance, permission or block? | `CLAUDE.md`, `.claude/settings.json`, `.claude/hooks` | Planned |
| 14 | Who tests the AI that writes the tests? | `evals/` | Planned |
| 15 | From one change to a yes or no | `.claude/skills/evidence-pack` | Planned |

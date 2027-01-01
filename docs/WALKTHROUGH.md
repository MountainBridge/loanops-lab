# The architect's walkthrough

How I would take one customer problem from first conversation to a release decision, using this repo as the worked
example. Each step is a question, the decision I made, what I turned down, and the file that proves it.

**The problem.** AI now writes code quickly. In a lending system, one wrong limit can approve a loan that should have
been declined, or book a payment twice. So when a rule changes, how do you prove nothing else broke?

```mermaid
flowchart LR
    A[1 Discover<br/>what can go wrong?] --> B[2 Design<br/>what shape fits?]
    B --> C[3 Build<br/>how do the parts talk?]
    C --> D[4 Guard<br/>what must never happen?]
    D --> E[5 Prove<br/>can we release?]
```

## 1. Discover: what can go wrong?

| Question | Decision | Proof |
|---|---|---|
| What does the system decide? | Five yes-or-no policy rules, then a 0–100 risk score, then approve, refer or decline | `services/origination-svc/app/rules.py` |
| What happens to the money? | Every payment is a balanced double entry, checked against the bank statement | `services/payments-svc` (`Ledger.java`) |
| What if a payment is sent twice? | The payment reference is the key: same details return the original, different details return 409 | `LOAN-201`, `LOAN-202` in [stories.md](stories.md) |
| Where are today's tests blind? | Changing the debt-to-income cap, maximum amount, maximum term or refer band breaks no existing test | [Known gaps](../README.md#known-gaps), `evals/report.md` |

## 2. Design: what shape fits?

| Question | Decision | Turned down, and why |
|---|---|---|
| Workflow or agent? | The step order is fixed in code. A model is used only where judgement is needed: reading a diff, imagining edge cases, writing a summary | A free-running agent for everything: harder to predict, cost and audit |
| One agent or several? | Small specialists, each with its own context and the fewest tools it needs | One agent with every tool: a long context and too much access |
| Tool, skill or MCP server? | Actions on the platform go through one MCP server, so any client can reuse them. Procedures are skills | Custom glue code for each app |

Proof: `agents/regression-orchestrator/orchestrator/pipeline.py`, `orchestrator/agents.py`, `mcp/loanops-mcp`,
`.claude/skills/`.

## 3. Build: how do the parts talk?

| Question | Decision | Proof |
|---|---|---|
| What does the next agent know? | Only what the handoff says, so every fact is passed explicitly | `pipeline.py` |
| How does code trust a model's answer? | The answer must match a schema. Code then checks meaning, such as whether the story ID exists. One retry with the exact errors, then a loud failure | `ask()` in `pipeline.py`, `orchestrator/schemas/` |
| What does a model see when a tool fails? | An error it can act on: what failed, the category, and whether a retry makes sense | `fail()` in `mcp/loanops-mcp/src/server.ts` |
| What goes into the context, and what does it cost? | Stable content first so it can be cached. Large diffs are trimmed to a budget and every cut is logged | `orchestrator/prompts.py`, `orchestrator/budget.py` |

## 4. Guard: what must never happen?

| Question | Decision | Proof |
|---|---|---|
| Guidance or guarantee? | `CLAUDE.md` guides, permissions allow, ask or deny, and hooks block | `CLAUDE.md`, `.claude/settings.json`, `.claude/hooks/` |
| Who checks the AI that writes the tests? | 30 known rule changes with expected answers, a scorecard and pass marks | `evals/`, `evals/thresholds.json` |

## 5. Prove: can we release?

One rule change goes in. Out comes an evidence pack: what changed, which scenarios were tested, every result, and a
recommendation. If any test failed, code turns MERGE into HOLD, whatever the model wrote. The agent drafts a pull
request but never opens it. A person decides.

Proof: `agents/regression-orchestrator`, `.claude/skills/evidence-pack`.

## What is real today, and what is not

- The services, tests, MCP server, hooks, schema checks and release guardrail run today.
- The agent pipeline and the 30-case eval have run only on prepared sample replies, not on a live model. Their scores
  show that the pipeline and grader work, not how well the model does.
- The `test-writer` and `test-runner` agents are defined, but plain code does those two steps today.
- AWS deployment is planned, not built. See [Milestones](../README.md#milestones).

New to agents? Start with [agent-from-zero](https://github.com/MountainBridge/agent-from-zero): model, tool, loop,
MCP, skills and SDK in six small runnable parts.

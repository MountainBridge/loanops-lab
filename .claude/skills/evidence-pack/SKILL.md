---
name: evidence-pack
description: Produce, read or review a LoanOps regression evidence pack (evidence/<run>/) for a rule change - run the orchestrator, check every required file, summarise results honestly, and draft the PR text without calling GitHub. Use when asked for "evidence", a regression report for a PR, whether a rule change is safe to merge, or what the agent found.
---

# Evidence pack

An evidence pack is the folder the regression orchestrator writes for one change. It is what a reviewer reads
instead of trusting the agent. This skill is the procedure; the guarantees live in code and hooks.

## 1. Produce it

From `agents/regression-orchestrator/`:

- No API key / demo: `python3 -m orchestrator --dry-run` (or `--case recon-tolerance-100` for payments).
- A real change: `git diff main -- services | python3 -m orchestrator --diff -` (needs `ANTHROPIC_API_KEY`;
  caps: `--budget-usd`, `--token-budget`, `--context-budget`).

Exit code: 0 = MERGE, 1 = HOLD / NEEDS_HUMAN, 2 = the pipeline itself failed (report the error; never retry silently).

## 2. Check it is complete

`evidence/<run>/` must contain:

| File | Proves |
|---|---|
| `change.patch`, `apply.log` ("Applied patch") | the change under test really was applied |
| `budget.json` | what the model did NOT see (every trim has a reason) |
| `context.json`, `scenarios.json` | the agent's reading of the change, schema-valid |
| `test_agent_*.py` / `AgentGenerated*Test.java`, `agent_*.feature` | generated tests (pytest / JUnit, Karate) |
| `junit.xml` / `junit-java.log`, `results.json` | raw results, one row per test |
| `evidence.json`, `summary.md` | narrative + recommendation |
| `tokens.json` | tokens per call; `source` says fixture / estimate / live |
| `pr/branch.txt`, `pr/PR.md`, `pr/pr.json` | the PR proposal (`github_called: false`) |

A missing file is a finding, not something to fill in by hand.

## 3. Summarise it honestly

Lead with the recommendation and the counts from `summary.md`, then:
- quote failing test names exactly as in `results.json`;
- say which failures are TEST_BUG (an old test encoding the old rule) vs PRODUCT_BUG (see docs/LEARN.md §4);
- if `tokens.json` says `fixture` or `estimate`, say the numbers were not measured;
- never upgrade HOLD to MERGE. Code already forces HOLD when any test fails; don't argue with it.

## 4. Raise the PR (human step)

The pipeline only writes `pr/`. Opening the PR is a human (or CI) action:

```bash
git switch -c "$(cat evidence/<run>/pr/branch.txt)"
# copy generated tests into tests/ (agents may only write there: .claude/hooks/guard_writes.py)
gh pr create --draft --title "..." --body-file evidence/<run>/pr/PR.md
```

Never push to `main` and never force-push (`.claude/hooks/guard_git_push.py` blocks both).

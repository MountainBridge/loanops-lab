# regression-orchestrator (M4)

Reads a PR diff and produces a regression **evidence pack**: which rules changed, scenarios that prove the
new behaviour, generated tests, a run of generated + existing tests against the change, and a recommendation.

```mermaid
flowchart LR
  diff[PR diff] --> cr[context-reader<br/>Read/Grep/Glob]
  cr -- context.json --> sw[scenario-writer<br/>Read + MCP resources]
  sw -- scenarios.json<br/>strict tool + schema-validated --> r[render: pytest · JUnit · Karate<br/>code, not a model]
  r --> run[apply diff to scratch copy<br/>run generated + existing pytest]
  run -- junit.xml --> ep[evidence-packer<br/>no tools]
  ep --> g{guardrail:<br/>failures ⇒ no MERGE}
  g --> pack[(evidence/run-id/)]
  pack --> pr[pr-raiser<br/>no tools] --> prf[(evidence/run-id/pr/<br/>never sent to GitHub)]
```

```bash
pip install -r requirements.txt
python3 -m pytest -q                 # dry-run + live-mode-with-fake-client tests, no API key
python3 -m orchestrator --dry-run    # prints HOLD + path to evidence/dryrun-min-credit-score-600/summary.md
python3 -m orchestrator --dry-run --case recon-tolerance-100   # a payments-svc change: JUnit + Karate
```

Live mode (`--diff file.patch`, needs `ANTHROPIC_API_KEY`) runs context-reader and evidence-packer as their own
Agent SDK sessions (own system prompt, tool allow-list, `max_turns`, `max_budget_usd`, JSON-schema
`output_format`). The scenario-writer is one **Messages API** call with a **strict tool** forced by
`tool_choice`, and a **cached prefix** (instructions + few-shot + policy/ledger source + schema + stories +
personas) marked with `cache_control`. Per-call token usage (input / cache write / cache read / output) goes to
`tokens.json`; dry-run numbers come from `fixtures/<case>/usage.json` and are labelled `fixture`.

M5 pieces: `prompts.py` (system prompt, output contract, few-shot, app context) · `strict.py` (schema → strict
subset; full schema still validated in code) · `budget.py` (context-budget guard → `budget.json`) ·
`render.py` (pytest, JUnit, Karate) · `runners.py` (pytest; JUnit via Maven or offline javac).

| Piece | Status |
|---|---|
| context-reader, scenario-writer, evidence-packer | ✅ in the working path (fake + live backends) |
| strict-tool structured output, prompt caching, token log, context budget | ✅ M5 (live path unit-tested with a fake client) |
| Karate/Gherkin + JUnit rendering | ✅ M5; Gherkin syntax checked on every run; generated Karate is not executed here (needs the stack + Maven) |
| test-writer, test-runner | defined (tools, prompts); M4 path uses a code renderer + direct pytest run instead |
| pr-raiser | ✅ M6: writes `pr/branch.txt`, `pr/PR.md`, `pr/pr.json` to the evidence pack; no tools, never calls GitHub; forced to draft unless MERGE |
| model-driven variant (`agentic_options`) | options built and unit-tested; not yet run live |

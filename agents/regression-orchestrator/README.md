# regression-orchestrator (M4)

Reads a PR diff and produces a regression **evidence pack**: which rules changed, scenarios that prove the
new behaviour, generated tests, a run of generated + existing tests against the change, and a recommendation.

```mermaid
flowchart LR
  diff[PR diff] --> cr[context-reader<br/>Read/Grep/Glob]
  cr -- context.json --> sw[scenario-writer<br/>Read + MCP resources]
  sw -- scenarios.json<br/>schema-validated --> r[render_pytest<br/>code, not a model]
  r --> run[apply diff to scratch copy<br/>run generated + existing pytest]
  run -- junit.xml --> ep[evidence-packer<br/>no tools]
  ep --> g{guardrail:<br/>failures ⇒ no MERGE}
  g --> pack[(evidence/run-id/)]
```

```bash
pip install -r requirements.txt
python3 -m pytest -q                 # 12 dry-run tests, no API key
python3 -m orchestrator --dry-run    # prints HOLD + path to evidence/dryrun-min-credit-score-600/summary.md
```

Live mode (`--diff file.patch`, needs `ANTHROPIC_API_KEY`) runs each subagent as its own Agent SDK session
with its own system prompt, tool allow-list, `max_turns`, `max_budget_usd` and a JSON-schema `output_format`.

| Piece | Status |
|---|---|
| context-reader, scenario-writer, evidence-packer | ✅ in the working path (fake + live backends) |
| test-writer, test-runner | defined (tools, prompts); M4 path uses a code renderer + direct pytest run instead |
| pr-raiser | stub until M6 (PreToolUse hook must exist first) |
| model-driven variant (`agentic_options`) | options built and unit-tested; not yet run live |
| Karate/Gherkin rendering, prompt caching | M5 |

# regression-orchestrator

- Test: `python3 -m pytest -q` (dry-run only; no API key needed) · Demo: `python3 -m orchestrator --dry-run`
- Live: `ANTHROPIC_API_KEY=... python3 -m orchestrator --diff change.patch --budget-usd 1` (services not required)
- Step order lives in `orchestrator/pipeline.py`; subagent prompts/tools in `orchestrator/agents.py`; JSON schemas in `orchestrator/schemas/`.
- Every subagent output is schema-validated in code; add a schema before adding a subagent that returns data.
- Never let a subagent have the Agent tool (depth cap = 1). Never apply diffs to the real tree; use the scratch copy.
- Anything that changes per run goes in the handoff (user message), never in `prompts.app_context()`: the prefix must stay byte-identical or the cache never hits.
- Strict tools reject `minimum`/`maximum`/`oneOf`…: keep them in the schema file; `strict.py` relaxes the copy sent to the API and code validates the full schema.
- New dry-run case = `fixtures/<case>/` with `change.patch` + one JSON per subagent (a JSON list = responses in call order).

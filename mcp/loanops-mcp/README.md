# loanops-mcp

An MCP server (TypeScript SDK, stdio) that lets Claude operate the LoanOps Lab services.

| Kind | Name | What it does |
|---|---|---|
| tool | `submit_application` | POST origination-svc `/applications` → decision (structured output) |
| tool | `get_decision` | GET `/applications/{id}` (read-only, idempotent) |
| tool | `post_payment` | POST payments-svc `/payments` (idempotent by `reference`; 409 → `isError` conflict) |
| tool | `run_recon` | POST `/reconciliation` (read-only) |
| resource | `schema://loan` | live `/openapi.json` schemas + payments contract |
| resource | `policy://rules` | tunables parsed from `services/origination-svc/app/rules.py` |
| prompt | `triage-failure` | turns a failing test into a PRODUCT_BUG / TEST_BUG / ENVIRONMENT / DATA triage |

```bash
npm ci && npm run build
npm test                          # smoke test: services + stdio client + every persona
npx @modelcontextprotocol/inspector node dist/src/index.js   # poke it by hand
```

In Claude Code (from the repo root) the server is picked up from `.mcp.json`; check with `/mcp`.

**Tools vs resources vs prompts.** Tools are *actions the model chooses to take* (they can change state).
Resources are *context the application or user attaches* (read-only, addressed by URI). Prompts are *templates
the user invokes* (e.g. a slash command). Same data can be both: `get_decision` is a tool because the model must
choose an id at run time; `policy://rules` is a resource because it is the same fixed document every time.

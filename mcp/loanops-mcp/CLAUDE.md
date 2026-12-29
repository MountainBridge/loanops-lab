# loanops-mcp

- Build: `npm run build` (tsc → `dist/`) · Test: `npm test` (starts both services if not running, talks stdio) · Run: `npm start`
- Registered for Claude Code in the repo-root `.mcp.json` as server `loanops` (build first; `dist/` is git-ignored).
- `src/server.ts` = tools/resources/prompt; `src/http.ts` = HTTP + error categories; `src/policy.ts` parses `rules.py`.
- Never write to stdout outside the SDK (it is the JSON-RPC channel); log to stderr.
- Every failed HTTP call → `isError: true` with `{service, status, category, retryable, detail}`. Don't throw, don't hide.
- Tool inputs use snake_case and spell out units (`amount_minor`); map to the service's camelCase in the handler.

# loan-ui

- `npm run dev` (5173, proxies `/api` → `ORIGINATION_URL`, default http://localhost:8000).
- Every interactive element has a `data-testid`; Playwright selects only by test id or role. Don't remove them.

# origination-svc

- Run: `uvicorn app.main:app --reload --port 8000` · Test: `pytest -q`
- `app/rules.py` is the single source of decision logic: keep it pure (no I/O, clock, randomness).
- Decision bands: score ≤40 APPROVED, 41–70 REFERRED, >70 DECLINED; any policy failure → DECLINED with `risk_score: null`.
- Policy codes are stable API (`POL-0n_*`); tests and the M3 MCP server match on them. Add new codes, don't rename.

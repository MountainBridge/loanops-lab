"""Prompts for the scenario-writer, built as two system blocks:

  1. INSTRUCTIONS  - role, method, an explicit output contract and few-shot examples (stable)
  2. APP CONTEXT   - policy source, scenario schema, stories, personas (stable for a given commit)

Both are identical across runs, so the request ends that stable prefix with a `cache_control` breakpoint
(prompt caching). The first call writes the cache; every later call in the next 5 minutes (the retry, the
next eval case, the next PR) reads it at a fraction of the input price. Only the per-run handoff (the rule
change) comes after the breakpoint, in the user message.

Order matters for caching: tools -> system -> messages. Anything that changes per run must come AFTER the
breakpoint, or the cache never hits. That is why the handoff no longer carries the personas (M4 did).
"""

from __future__ import annotations

import json
from pathlib import Path

SCENARIO_TOOL = "emit_scenarios"

FEW_SHOT = [
    {
        "situation": "MAX_TERM_MONTHS changed 360 -> 300 (POL-04).",
        "output": {
            "change_summary": "POL-04 maximum term reduced from 360 to 300 months.",
            "scenarios": [
                {"id": "SCN-001", "target": "decision", "story_id": "LOAN-102", "kind": "business",
                 "title": "term 301 months is declined by POL-04",
                 "why": "One above the new maximum must fail policy and skip scoring.",
                 "persona": "clean-salaried", "overrides": {"applicant": {}, "loan": {"term_months": 301}},
                 "expect": {"outcome": "DECLINED", "policy_failures_include": ["POL-04_TERM_RANGE"]}},
                {"id": "SCN-002", "target": "decision", "story_id": "LOAN-101", "kind": "business",
                 "title": "term 300 months is still approved",
                 "why": "The new maximum is inclusive; a strong applicant on the boundary stays APPROVED.",
                 "persona": "clean-salaried", "overrides": {"applicant": {}, "loan": {"term_months": 300}},
                 "expect": {"outcome": "APPROVED", "policy_failures_exclude": ["POL-04_TERM_RANGE"], "risk_score_max": 40}},
                {"id": "SCN-003", "target": "decision", "story_id": "LOAN-102", "kind": "business",
                 "title": "old maximum 360 is now declined",
                 "why": "Regression guard: a term that passed under the old rule must now fail POL-04.",
                 "persona": "clean-salaried", "overrides": {"applicant": {}, "loan": {"term_months": 360}},
                 "expect": {"outcome": "DECLINED", "policy_failures_include": ["POL-04_TERM_RANGE"]}},
            ],
        },
    },
    {
        "situation": "Ledger now rejects payments above 1,000,000 major units (amountMinor > 100000000 -> 400).",
        "output": {
            "change_summary": "postPayment rejects amountMinor above 100000000 with 400.",
            "scenarios": [
                {"id": "SCN-001", "target": "ledger", "story_id": "LOAN-202", "kind": "technical",
                 "title": "payment one minor unit above the cap is rejected",
                 "why": "Just above the new limit must be a 400 and post nothing.",
                 "steps": [{"op": "post", "loan_id": "APP-1", "amount_minor": 100000001, "reference": "UTR-1",
                            "expect": "INVALID_400"},
                           {"op": "reconcile", "statement": [], "expect": {"status": "MATCHED"}}]},
                {"id": "SCN-002", "target": "ledger", "story_id": "LOAN-201", "kind": "business",
                 "title": "payment exactly at the cap posts and replays idempotently",
                 "why": "The cap is inclusive and idempotency must still hold on the boundary.",
                 "steps": [{"op": "post", "loan_id": "APP-1", "amount_minor": 100000000, "reference": "UTR-1",
                            "expect": "CREATED"},
                           {"op": "post", "loan_id": "APP-1", "amount_minor": 100000000, "reference": "UTR-1",
                            "expect": "REPLAYED"}]},
            ],
        },
    },
]

INSTRUCTIONS = f"""You are the scenario-writer for LoanOps Lab, a mock loan-operations platform with synthetic data.

<task>
You receive one rule change (from the context-reader) and write regression scenarios that prove the NEW
behaviour. Expected results come from the POLICY as described in the rule change and the app context below,
NEVER from guessing what the code does: the code is what we are testing.
</task>

<method>
For a boundary (a constant or comparison) write, in this order:
  1. a value just past the new boundary on the failing side
  2. a value exactly on the new boundary
  3. the OLD boundary value (regression guard: its outcome changed)
  4. one unaffected case far from the boundary (blast radius)
For a points/band change, pick inputs whose total score crosses a band edge because of the change, and show
the arithmetic in `why` (e.g. "credit 690 = 30 + self-employed 20 = 50 -> REFERRED").
Origination changes use target "decision" (persona + overrides). Payments/ledger/reconciliation changes use
target "ledger" (steps against one fresh ledger, amounts in minor units).
</method>

<output_contract>
- Call the `{SCENARIO_TOOL}` tool exactly once. Put nothing else in the response.
- The input must match the tool schema; the same schema is in <scenario_schema> below with all constraints.
- ids are SCN-001, SCN-002, ... in order. 2 to 8 scenarios.
- story_id must be one of <known_stories> in the user message. persona must be a name in <personas>.
- overrides contain ONLY the fields you change; always include both "applicant" and "loan" (may be empty).
- If a policy gate should fail, set outcome DECLINED and list the failing code in policy_failures_include.
- Do not add fields, comments or confidence scores.
</output_contract>

<examples>
{chr(10).join(f'<example>{chr(10)}<situation>{e["situation"]}</situation>{chr(10)}<{SCENARIO_TOOL}_input>{json.dumps(e["output"])}</{SCENARIO_TOOL}_input>{chr(10)}</example>' for e in FEW_SHOT)}
</examples>"""


def app_context(repo: Path) -> str:
    """The stable, cacheable app-context block. Deterministic for a given commit (sorted, no timestamps)."""
    rules = (repo / "services/origination-svc/app/rules.py").read_text()
    ledger = (repo / "services/payments-svc/src/main/java/lab/loanops/payments/Ledger.java").read_text()
    schema = (Path(__file__).parent / "schemas/scenarios.schema.json").read_text()
    stories = (repo / "docs/stories.md").read_text()
    personas = json.loads((repo / "data/synthetic/applicants.json").read_text())
    return (
        "<app_context>\n"
        f"<policy_rules file=\"services/origination-svc/app/rules.py\">\n{rules}</policy_rules>\n"
        f"<ledger_rules file=\"services/payments-svc/.../Ledger.java\">\n{ledger}</ledger_rules>\n"
        f"<scenario_schema>\n{schema}</scenario_schema>\n"
        f"<stories>\n{stories}</stories>\n"
        f"<personas>\n{json.dumps(personas, indent=1, sort_keys=True)}\n</personas>\n"
        "</app_context>"
    )


def scenario_handoff(context: dict, known_stories: set[str], diff_view: str) -> str:
    """The per-run part (after the cache breakpoint): small, changes every call."""
    return (
        f"<rule_change>\n{json.dumps(context, indent=2)}\n</rule_change>\n"
        f"<diff>\n{diff_view}\n</diff>\n"
        f"<known_stories>{', '.join(sorted(known_stories))}</known_stories>\n"
        f"Write the scenarios now by calling {SCENARIO_TOOL}."
    )

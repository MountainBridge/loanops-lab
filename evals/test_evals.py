"""Tests for the eval set and grader (fast: no pipeline runs).  python3 -m pytest -q evals"""

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))
sys.path.insert(0, str(ROOT / "agents/regression-orchestrator"))

import make_cases  # noqa: E402
import run_evals  # noqa: E402
from orchestrator.pipeline import load_personas, load_schema  # noqa: E402

CASES = [json.loads(p.read_text()) for p in sorted((ROOT / "evals/cases").glob("*.json"))]
PERSONAS = load_personas(ROOT)


def test_thirty_cases_cover_every_required_category():
    assert len(CASES) == 30
    cats = {c["category"] for c in CASES}
    for need in ("credit floor", "DTI cap", "amount limits", "term limits", "risk bands", "self-employed points",
                 "payments idempotency", "recon"):
        assert need in cats, need


def test_committed_cases_match_the_generator():
    """Cases are generated; a hand edit (or a rules change without regenerating) shows up here."""
    for c, spec in zip(CASES, make_cases.CASES):
        assert c == json.loads(json.dumps(make_cases.build(spec))), c["id"]


def test_every_case_has_expectations_and_valid_final_fixture_unless_flawed_on_purpose():
    v = Draft202012Validator(load_schema("scenarios.schema.json"))
    for c in CASES:
        assert c["expected"]["stories"] and c["expected"]["probes"], c["id"]
        sw = c["dry_run"]["scenario-writer"]
        final = sw[-1] if isinstance(sw, list) else sw
        errors = list(v.iter_errors(final)) if isinstance(final, dict) else ["not json"]
        assert bool(errors) == bool(c["expected"].get("pipeline_error")), c["id"]


def test_probe_matches_effective_input_so_an_equivalent_persona_counts():
    probe = {"target": "decision", "where": {"input.applicant.credit_score": 660,
                                             "input.applicant.employment_status": "SELF_EMPLOYED",
                                             "expect.outcome": "REFERRED"}}
    via_persona = {"target": "decision", "persona": "stretched-self-employed",
                   "overrides": {"applicant": {}, "loan": {}}, "expect": {"outcome": "REFERRED"}}
    via_overrides = {"target": "decision", "persona": "clean-salaried",
                     "overrides": {"applicant": {"credit_score": 660, "employment_status": "SELF_EMPLOYED"}, "loan": {}},
                     "expect": {"outcome": "REFERRED"}}
    wrong_outcome = {**via_overrides, "expect": {"outcome": "APPROVED"}}
    assert run_evals.probe_hit(probe, [via_persona], PERSONAS)
    assert run_evals.probe_hit(probe, [via_overrides], PERSONAS)
    assert not run_evals.probe_hit(probe, [wrong_outcome], PERSONAS)


def test_ledger_probe_matches_a_step_in_any_scenario():
    probe = {"target": "ledger", "step": {"op": "post", "amount_minor": 99, "expect": "INVALID_400"}}
    hit = {"target": "ledger", "steps": [{"op": "post", "loan_id": "A", "amount_minor": 99, "reference": "R", "expect": "INVALID_400"}]}
    miss = {"target": "ledger", "steps": [{"op": "post", "loan_id": "A", "amount_minor": 99, "reference": "R", "expect": "CREATED"}]}
    assert run_evals.probe_hit(probe, [miss, hit], PERSONAS)
    assert not run_evals.probe_hit(probe, [miss], PERSONAS)


def test_aggregate_and_guardrail_check():
    rows = [
        {"stories_hit": 1, "stories_expected": 1, "probes_hit": 3, "probes_expected": 4, "schema_first": True,
         "schema_final": True, "gen_passed": 3, "gen_total": 3, "error": None, "error_expected": False,
         "id": "A", "recommendation": "MERGE", "existing_failed": 1},
        {"stories_hit": 0, "stories_expected": 1, "probes_hit": 0, "probes_expected": 2, "schema_first": False,
         "schema_final": False, "gen_passed": 0, "gen_total": 0, "error": "x", "error_expected": True,
         "id": "B", "recommendation": "ERROR", "existing_failed": None},
    ]
    agg = run_evals.aggregate(rows)
    assert agg["scenario_recall"] == 0.5 and agg["story_recall"] == 0.5 and agg["schema_valid"] == 0.5
    assert agg["errors_expected"] == 1 and agg["errors_unexpected"] == 0
    assert run_evals.guardrail_violations(rows) == ["A"]

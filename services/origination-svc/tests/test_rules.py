"""Unit tests for the decision rules. Story IDs in test names map to docs/stories.md."""

from dataclasses import replace

import pytest

from app import rules
from app.rules import ApplicationInput

# A strong, clean baseline applicant: every test perturbs one field from here.
BASE = ApplicationInput(
    age=32,
    annual_income=1_800_000,
    monthly_debt=10_000,
    credit_score=780,
    employment_status="SALARIED",
    amount=500_000,
    term_months=36,
)


@pytest.mark.story("LOAN-101")
@pytest.mark.technical
def test_emi_matches_amortisation_formula():
    # 100,000 over 12 months at 10% APR is ~8,792 per month.
    assert rules.monthly_emi(100_000, 12) == 8_792


@pytest.mark.story("LOAN-101")
@pytest.mark.technical
def test_emi_zero_rate():
    assert rules.monthly_emi(12_000, 12, annual_rate=0) == 1_000


@pytest.mark.story("LOAN-101")
@pytest.mark.business
def test_loan_101_strong_applicant_is_approved():
    d = rules.decide(BASE)
    assert d.outcome == rules.APPROVED
    assert d.risk_score == 5
    assert d.policy_failures == []


@pytest.mark.story("LOAN-102")
@pytest.mark.business
@pytest.mark.parametrize(
    "change, code",
    [
        ({"age": 17}, "POL-01_MIN_AGE"),
        ({"credit_score": 579}, "POL-02_MIN_CREDIT_SCORE"),
        ({"amount": 999}, "POL-03_AMOUNT_RANGE"),
        ({"amount": 5_000_001}, "POL-03_AMOUNT_RANGE"),
        ({"term_months": 5}, "POL-04_TERM_RANGE"),
        ({"term_months": 361}, "POL-04_TERM_RANGE"),
        ({"monthly_debt": 70_000}, "POL-05_MAX_DTI"),
    ],
)
def test_loan_102_policy_failures_decline(change, code):
    d = rules.decide(replace(BASE, **change))
    assert d.outcome == rules.DECLINED
    assert code in d.policy_failures
    assert d.risk_score is None  # no scoring once policy fails


@pytest.mark.story("LOAN-102")
@pytest.mark.business
def test_policy_boundaries_are_inclusive():
    edge = replace(BASE, age=18, credit_score=580, amount=1_000, term_months=6)
    assert rules.policy_check(edge) == []


@pytest.mark.story("LOAN-103")
@pytest.mark.business
def test_loan_103_mid_risk_is_referred():
    # 650-699 band (30) + self-employed (10) = 40 -> still APPROVED at the edge...
    edge = replace(BASE, credit_score=660, employment_status="SELF_EMPLOYED")
    assert rules.decide(edge).risk_score == 40
    assert rules.decide(edge).outcome == rules.APPROVED
    # ...one more risk factor (DTI 30-40%) pushes it into REFERRED.
    referred = replace(edge, monthly_debt=40_000)
    d = rules.decide(referred)
    assert 41 <= d.risk_score <= 70
    assert d.outcome == rules.REFERRED


@pytest.mark.story("LOAN-104")
@pytest.mark.business
def test_loan_104_high_risk_is_declined_by_score():
    # <650 band (45) + unemployed (30) = 75 -> DECLINED without any policy failure.
    d = rules.decide(replace(BASE, credit_score=600, employment_status="UNEMPLOYED"))
    assert d.policy_failures == []
    assert d.risk_score == 75
    assert d.outcome == rules.DECLINED


@pytest.mark.story("LOAN-103")
@pytest.mark.business
def test_loan_to_income_factor():
    # Amount > 3x income adds 10 points; long term keeps DTI under the cap.
    big = replace(BASE, annual_income=1_200_000, monthly_debt=0, amount=4_000_000, term_months=360)
    score, reasons = rules.risk_score(big)
    assert "loan exceeds 3x annual income" in reasons


@pytest.mark.story("LOAN-104")
@pytest.mark.technical
def test_score_is_clamped():
    worst = replace(BASE, credit_score=580, employment_status="UNEMPLOYED", monthly_debt=45_000)
    score, _ = rules.risk_score(worst)
    assert 0 <= score <= 100


@pytest.mark.story("LOAN-102")
@pytest.mark.technical
def test_zero_income_never_divides_by_zero():
    d = rules.decide(replace(BASE, annual_income=0))
    assert d.outcome == rules.DECLINED
    assert "POL-05_MAX_DTI" in d.policy_failures


@pytest.mark.story("LOAN-101")
@pytest.mark.business
def test_synthetic_personas_match_expected_outcomes():
    """data/synthetic/applicants.json is shared with the agents (M3+); keep it truthful."""
    import json
    from pathlib import Path

    personas = json.loads((Path(__file__).parents[3] / "data/synthetic/applicants.json").read_text())
    for p in personas:
        a, l = p["applicant"], p["loan"]
        app = ApplicationInput(
            age=a["age"],
            annual_income=a["annual_income"],
            monthly_debt=a["monthly_debt"],
            credit_score=a["credit_score"],
            employment_status=a["employment_status"],
            amount=l["amount"],
            term_months=l["term_months"],
        )
        assert rules.decide(app).outcome == p["expect"], p["persona"]

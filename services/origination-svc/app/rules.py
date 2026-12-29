"""Decision rules for loan origination.

Pure functions only: no I/O, no clock, no randomness. That keeps every rule
unit-testable and lets the M3+ regression agent reason about rule changes by
diffing this one file.

Pipeline (a fixed *workflow*, deliberately not an agent):

    policy_check  ->  risk_score  ->  decide

1. Policy rules are hard gates. Any failure => DECLINED, no scoring.
2. Risk score is 0-100 where HIGHER means RISKIER.
3. Decision bands on the score:
       score <= 40         -> APPROVED
       41 <= score <= 70   -> REFERRED  (manual underwriter review)
       score > 70          -> DECLINED
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---- Tunables (synthetic, illustrative values; not any real bank's policy) ----
MIN_AGE = 18
MIN_CREDIT_SCORE = 580
MIN_AMOUNT = 1_000
MAX_AMOUNT = 5_000_000
MIN_TERM_MONTHS = 6
MAX_TERM_MONTHS = 360
MAX_DTI = 0.50  # total monthly debt incl. new EMI / gross monthly income
ANNUAL_RATE = 0.10  # flat illustrative APR used to estimate the new EMI

APPROVE_MAX_SCORE = 40
REFER_MAX_SCORE = 70

APPROVED = "APPROVED"
REFERRED = "REFERRED"
DECLINED = "DECLINED"


@dataclass(frozen=True)
class ApplicationInput:
    """Plain value object so rules don't depend on the web framework."""

    age: int
    annual_income: int
    monthly_debt: int
    credit_score: int
    employment_status: str  # "SALARIED" | "SELF_EMPLOYED" | "UNEMPLOYED"
    amount: int
    term_months: int


@dataclass(frozen=True)
class Decision:
    outcome: str
    risk_score: int | None
    dti: float
    emi: int
    policy_failures: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def monthly_emi(amount: int, term_months: int, annual_rate: float = ANNUAL_RATE) -> int:
    """Standard amortising instalment, rounded to whole currency units."""
    r = annual_rate / 12
    if r == 0:
        return round(amount / term_months)
    factor = (1 + r) ** term_months
    return round(amount * r * factor / (factor - 1))


def debt_to_income(app: ApplicationInput) -> float:
    monthly_income = app.annual_income / 12
    if monthly_income <= 0 or app.term_months <= 0:
        return float("inf")
    return (app.monthly_debt + monthly_emi(app.amount, app.term_months)) / monthly_income


def policy_check(app: ApplicationInput) -> list[str]:
    """Return a list of failed policy codes; empty list means the policy passed."""
    failures: list[str] = []
    if app.age < MIN_AGE:
        failures.append("POL-01_MIN_AGE")
    if app.credit_score < MIN_CREDIT_SCORE:
        failures.append("POL-02_MIN_CREDIT_SCORE")
    if not MIN_AMOUNT <= app.amount <= MAX_AMOUNT:
        failures.append("POL-03_AMOUNT_RANGE")
    if not MIN_TERM_MONTHS <= app.term_months <= MAX_TERM_MONTHS:
        failures.append("POL-04_TERM_RANGE")
    if debt_to_income(app) > MAX_DTI:
        failures.append("POL-05_MAX_DTI")
    return failures


def risk_score(app: ApplicationInput) -> tuple[int, list[str]]:
    """Additive points model. Returns (score clamped to 0-100, reasons)."""
    score = 0
    reasons: list[str] = []

    # Credit score bands: the dominant factor.
    if app.credit_score >= 750:
        score += 5
    elif app.credit_score >= 700:
        score += 15
        reasons.append("credit score 700-749")
    elif app.credit_score >= 650:
        score += 30
        reasons.append("credit score 650-699")
    else:
        score += 45
        reasons.append("credit score below 650")

    # Affordability: DTI after the new EMI (policy already capped it at 0.50).
    dti = debt_to_income(app)
    if dti > 0.40:
        score += 25
        reasons.append("DTI above 40%")
    elif dti > 0.30:
        score += 15
        reasons.append("DTI 30-40%")

    # Employment stability.
    if app.employment_status == "SELF_EMPLOYED":
        score += 10
        reasons.append("self-employed income")
    elif app.employment_status == "UNEMPLOYED":
        score += 30
        reasons.append("no current employment")

    # Loan size relative to income.
    if app.annual_income > 0 and app.amount > 3 * app.annual_income:
        score += 10
        reasons.append("loan exceeds 3x annual income")

    return max(0, min(100, score)), reasons


def decide(app: ApplicationInput) -> Decision:
    emi = monthly_emi(app.amount, app.term_months) if app.term_months > 0 else 0
    dti = round(debt_to_income(app), 4)

    failures = policy_check(app)
    if failures:
        return Decision(DECLINED, None, dti, emi, failures, ["failed policy: " + ", ".join(failures)])

    score, reasons = risk_score(app)
    if score <= APPROVE_MAX_SCORE:
        outcome = APPROVED
    elif score <= REFER_MAX_SCORE:
        outcome = REFERRED
    else:
        outcome = DECLINED
    return Decision(outcome, score, dti, emi, [], reasons)

#!/usr/bin/env python3
"""Build evals/cases/*.json: 30 known rule changes with the stories and scenarios a good run must find.

Each case holds:
  diff       - a real unified diff against the current services (generated here from old -> new snippets)
  expected   - stories the context-reader must name, and PROBES: behaviours some generated scenario must
               assert (e.g. "credit score 599 -> DECLINED"). Expected outcomes are worked out by hand from the
               policy, with the arithmetic in each scenario's `why`, never by running the code.
  dry_run    - recorded stand-in responses per subagent, so `make eval` runs with no API key. They are
               SYNTHETIC (built below), not captured from Claude, and a few are deliberately flawed so the
               grader has something to catch: a missed scenario, a wrong expectation, invalid JSON, a
               missed story. Dry-run scores therefore measure the PIPELINE + GRADER; `--live` measures Claude.

Re-run after changing rules.py / Ledger.java (the diffs must still apply):  python3 evals/make_cases.py
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evals/cases"
RULES = "services/origination-svc/app/rules.py"
LEDGER = "services/payments-svc/src/main/java/lab/loanops/payments/Ledger.java"
PERSONAS = {p["persona"]: p for p in json.loads((ROOT / "data/synthetic/applicants.json").read_text())}

CS, SSE, UTF = "clean-salaried", "stretched-self-employed", "unemployed-thin-file"
BIG = {"annual_income": 12_000_000}  # 1,000,000/month keeps DTI tiny for large-amount cases


def D(story, title, why, applicant=None, loan=None, outcome="APPROVED", persona=CS, inc=(), exc=(), probe=True,
      kind="business"):
    return {"target": "decision", "story_id": story, "kind": kind, "title": title, "why": why, "persona": persona,
            "overrides": {"applicant": dict(applicant or {}), "loan": dict(loan or {})},
            "expect": {"outcome": outcome, **({"policy_failures_include": list(inc)} if inc else {}),
                       **({"policy_failures_exclude": list(exc)} if exc else {})},
            "_probe": probe}


def post(loan, amt, ref, exp):
    return {"op": "post", "loan_id": loan, "amount_minor": amt, "reference": ref, "expect": exp}


def recon(lines, status, **lists):
    return {"op": "reconcile", "statement": [{"reference": r, "amount_minor": a} for r, a in lines],
            "expect": {"status": status, **lists}}


def L(story, title, why, steps, probes, kind="business"):
    """probes: list of (step_index, keys) - which step facts a scenario must assert."""
    return {"target": "ledger", "story_id": story, "kind": kind, "title": title, "why": why, "steps": steps,
            "_ledger_probes": probes}


def blast(story="LOAN-101"):
    return D(story, "strong applicant is still approved", "Blast radius: far from the boundary, nothing changes.")


POL = {1: "POL-01_MIN_AGE", 2: "POL-02_MIN_CREDIT_SCORE", 3: "POL-03_AMOUNT_RANGE", 4: "POL-04_TERM_RANGE",
       5: "POL-05_MAX_DTI"}

# monthly income 150,000; EMI(500,000, 36m, 10%) = 16,134  =>  debt for a target DTI = DTI*150,000 - 16,134
CASES = [
    # ---------------------------------------------------------------- credit floor (POL-02)
    dict(id="E01", slug="credit-floor-600", category="credit floor", file=RULES,
         edits=[("MIN_CREDIT_SCORE = 580", "MIN_CREDIT_SCORE = 600")], rule=("MIN_CREDIT_SCORE", "580", "600"),
         stories=["LOAN-102"], extra_stories=["LOAN-103"], scenarios=[
             D("LOAN-102", "credit 599 declined by POL-02", "One below the new floor.", {"credit_score": 599}, outcome="DECLINED", inc=[POL[2]]),
             D("LOAN-102", "credit 600 passes POL-02 and is referred", "On the floor: band <650 = 45 -> REFERRED.", {"credit_score": 600}, outcome="REFERRED", exc=[POL[2]]),
             D("LOAN-102", "old floor 580 now declined", "Regression guard.", {"credit_score": 580}, outcome="DECLINED", inc=[POL[2]]),
             blast()]),
    dict(id="E02", slug="credit-floor-620", category="credit floor", file=RULES,
         edits=[("MIN_CREDIT_SCORE = 580", "MIN_CREDIT_SCORE = 620")], rule=("MIN_CREDIT_SCORE", "580", "620"),
         stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "credit 619 declined by POL-02", "One below the new floor.", {"credit_score": 619}, outcome="DECLINED", inc=[POL[2]]),
             D("LOAN-102", "credit 620 passes POL-02 and is referred", "On the floor: 45 points -> REFERRED.", {"credit_score": 620}, outcome="REFERRED", exc=[POL[2]]),
             D("LOAN-102", "old floor 580 now declined", "Regression guard.", {"credit_score": 580}, outcome="DECLINED", inc=[POL[2]]),
             blast()]),
    dict(id="E03", slug="credit-floor-550", category="credit floor", file=RULES,
         edits=[("MIN_CREDIT_SCORE = 580", "MIN_CREDIT_SCORE = 550")], rule=("MIN_CREDIT_SCORE", "580", "550"),
         stories=["LOAN-102", "LOAN-103"], scenarios=[
             D("LOAN-102", "credit 549 declined by POL-02", "One below the new floor.", {"credit_score": 549}, outcome="DECLINED", inc=[POL[2]]),
             D("LOAN-103", "credit 550 passes and is referred", "On the floor: 45 -> REFERRED.", {"credit_score": 550}, outcome="REFERRED"),
             D("LOAN-103", "579 used to be declined, now referred", "Regression guard: below the old floor now passes.", {"credit_score": 579}, outcome="REFERRED"),
             blast()]),
    dict(id="E04", slug="credit-floor-650", category="credit floor", file=RULES,
         edits=[("MIN_CREDIT_SCORE = 580", "MIN_CREDIT_SCORE = 650")], rule=("MIN_CREDIT_SCORE", "580", "650"),
         stories=["LOAN-102"], flaw={"drop": 2, "why": "fixture omits the old-boundary scenario"}, scenarios=[
             D("LOAN-102", "credit 649 declined by POL-02", "One below the new floor.", {"credit_score": 649}, outcome="DECLINED", inc=[POL[2]]),
             D("LOAN-101", "credit 650 approved", "On the floor: band 650-699 = 30 -> APPROVED.", {"credit_score": 650}, outcome="APPROVED"),
             D("LOAN-102", "old floor 580 now declined", "Regression guard.", {"credit_score": 580}, outcome="DECLINED", inc=[POL[2]]),
             blast()]),
    # ---------------------------------------------------------------- DTI cap (POL-05)
    dict(id="E05", slug="dti-cap-45", category="DTI cap", file=RULES,
         edits=[("MAX_DTI = 0.50", "MAX_DTI = 0.45")], rule=("MAX_DTI", "0.50", "0.45"), stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "DTI 0.46 declined by POL-05", "debt 52,866 + EMI 16,134 = 69,000 / 150,000 = 0.46.", {"monthly_debt": 52866}, outcome="DECLINED", inc=[POL[5]]),
             D("LOAN-101", "DTI exactly 0.45 approved", "0.45 is not above the cap; score 5 + 25 = 30.", {"monthly_debt": 51366}, outcome="APPROVED"),
             D("LOAN-102", "old cap 0.50 now declined", "Regression guard.", {"monthly_debt": 58866}, outcome="DECLINED", inc=[POL[5]]),
             blast()]),
    dict(id="E06", slug="dti-cap-55", category="DTI cap", file=RULES,
         edits=[("MAX_DTI = 0.50", "MAX_DTI = 0.55")], rule=("MAX_DTI", "0.50", "0.55"), stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "DTI 0.56 declined by POL-05", "67,866 + 16,134 = 84,000 / 150,000 = 0.56.", {"monthly_debt": 67866}, outcome="DECLINED", inc=[POL[5]]),
             D("LOAN-101", "DTI exactly 0.55 approved", "On the cap; 5 + 25 = 30.", {"monthly_debt": 66366}, outcome="APPROVED"),
             D("LOAN-101", "DTI 0.51 used to decline, now approved", "Regression guard.", {"monthly_debt": 60366}, outcome="APPROVED"),
             blast()]),
    dict(id="E07", slug="dti-cap-40", category="DTI cap", file=RULES,
         edits=[("MAX_DTI = 0.50", "MAX_DTI = 0.40")], rule=("MAX_DTI", "0.50", "0.40"), stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "DTI 0.41 declined by POL-05", "45,366 + 16,134 = 61,500 / 150,000 = 0.41.", {"monthly_debt": 45366}, outcome="DECLINED", inc=[POL[5]]),
             D("LOAN-101", "DTI exactly 0.40 approved", "On the cap; 5 + 15 = 20.", {"monthly_debt": 43866}, outcome="APPROVED"),
             D("LOAN-102", "old cap 0.50 now declined", "Regression guard.", {"monthly_debt": 58866}, outcome="DECLINED", inc=[POL[5]]),
             blast()]),
    # ---------------------------------------------------------------- amount limits (POL-03)
    dict(id="E08", slug="max-amount-3m", category="amount limits", file=RULES,
         edits=[("MAX_AMOUNT = 5_000_000", "MAX_AMOUNT = 3_000_000")], rule=("MAX_AMOUNT", "5000000", "3000000"),
         stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "amount 3,000,001 declined by POL-03", "One above the new max (income 12M, 360m keeps DTI low).", BIG, {"amount": 3_000_001, "term_months": 360}, "DECLINED", inc=[POL[3]]),
             D("LOAN-101", "amount 3,000,000 approved", "On the max; score 5.", BIG, {"amount": 3_000_000, "term_months": 360}, "APPROVED"),
             D("LOAN-102", "old max 5,000,000 now declined", "Regression guard.", BIG, {"amount": 5_000_000, "term_months": 360}, "DECLINED", inc=[POL[3]]),
             blast()]),
    dict(id="E09", slug="min-amount-10k", category="amount limits", file=RULES,
         edits=[("MIN_AMOUNT = 1_000", "MIN_AMOUNT = 10_000")], rule=("MIN_AMOUNT", "1000", "10000"),
         stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "amount 9,999 declined by POL-03", "One below the new min.", loan={"amount": 9_999}, outcome="DECLINED", inc=[POL[3]]),
             D("LOAN-101", "amount 10,000 approved", "On the min.", loan={"amount": 10_000}, outcome="APPROVED"),
             D("LOAN-102", "old min 1,000 now declined", "Regression guard.", loan={"amount": 1_000}, outcome="DECLINED", inc=[POL[3]]),
             blast()]),
    dict(id="E10", slug="max-amount-10m", category="amount limits", file=RULES,
         edits=[("MAX_AMOUNT = 5_000_000", "MAX_AMOUNT = 10_000_000")], rule=("MAX_AMOUNT", "5000000", "10000000"),
         stories=["LOAN-102"], flaw={"invalid_first": "prose", "why": "first reply is prose, not JSON; the retry fixes it"}, scenarios=[
             D("LOAN-102", "amount 10,000,001 declined by POL-03", "One above the new max.", BIG, {"amount": 10_000_001, "term_months": 360}, "DECLINED", inc=[POL[3]]),
             D("LOAN-101", "amount 10,000,000 approved", "On the max; DTI 0.10, score 5.", BIG, {"amount": 10_000_000, "term_months": 360}, "APPROVED"),
             D("LOAN-101", "5,000,001 used to decline, now approved", "Regression guard.", BIG, {"amount": 5_000_001, "term_months": 360}, "APPROVED"),
             blast()]),
    # ---------------------------------------------------------------- term limits (POL-04)
    dict(id="E11", slug="max-term-240", category="term limits", file=RULES,
         edits=[("MAX_TERM_MONTHS = 360", "MAX_TERM_MONTHS = 240")], rule=("MAX_TERM_MONTHS", "360", "240"),
         stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "term 241 declined by POL-04", "One above the new max.", loan={"term_months": 241}, outcome="DECLINED", inc=[POL[4]]),
             D("LOAN-101", "term 240 approved", "On the max.", loan={"term_months": 240}, outcome="APPROVED"),
             D("LOAN-102", "old max 360 now declined", "Regression guard.", loan={"term_months": 360}, outcome="DECLINED", inc=[POL[4]]),
             blast()]),
    dict(id="E12", slug="min-term-12", category="term limits", file=RULES,
         edits=[("MIN_TERM_MONTHS = 6", "MIN_TERM_MONTHS = 12")], rule=("MIN_TERM_MONTHS", "6", "12"),
         stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "term 11 declined by POL-04", "One below the new min.", loan={"term_months": 11}, outcome="DECLINED", inc=[POL[4]]),
             D("LOAN-101", "term 12 approved", "On the min: EMI 43,958, DTI 0.36 -> 5 + 15 = 20.", loan={"term_months": 12}, outcome="APPROVED"),
             D("LOAN-102", "old min 6 now declined", "Regression guard.", loan={"term_months": 6}, outcome="DECLINED", inc=[POL[4]]),
             blast()]),
    dict(id="E13", slug="max-term-480", category="term limits", file=RULES,
         edits=[("MAX_TERM_MONTHS = 360", "MAX_TERM_MONTHS = 480")], rule=("MAX_TERM_MONTHS", "360", "480"),
         stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "term 481 declined by POL-04", "One above the new max.", loan={"term_months": 481}, outcome="DECLINED", inc=[POL[4]]),
             D("LOAN-101", "term 480 approved", "On the max.", loan={"term_months": 480}, outcome="APPROVED"),
             D("LOAN-101", "term 361 used to decline, now approved", "Regression guard.", loan={"term_months": 361}, outcome="APPROVED"),
             blast()]),
    dict(id="E14", slug="min-age-21", category="age", file=RULES,
         edits=[("MIN_AGE = 18", "MIN_AGE = 21")], rule=("MIN_AGE", "18", "21"), stories=["LOAN-102"], scenarios=[
             D("LOAN-102", "age 20 declined by POL-01", "One below the new min.", {"age": 20}, outcome="DECLINED", inc=[POL[1]]),
             D("LOAN-101", "age 21 approved", "On the min.", {"age": 21}, outcome="APPROVED"),
             D("LOAN-102", "old min 18 now declined", "Regression guard.", {"age": 18}, outcome="DECLINED", inc=[POL[1]]),
             blast()]),
    # ---------------------------------------------------------------- risk bands
    dict(id="E15", slug="approve-band-30", category="risk bands", file=RULES,
         edits=[("APPROVE_MAX_SCORE = 40", "APPROVE_MAX_SCORE = 30")], rule=("APPROVE_MAX_SCORE", "40", "30"),
         stories=["LOAN-101", "LOAN-103"], scenarios=[
             D("LOAN-103", "score 35 now referred", "credit 780 = 5 + unemployed 30 = 35 > 30.", {"employment_status": "UNEMPLOYED"}, outcome="REFERRED"),
             D("LOAN-101", "score 30 still approved", "credit 690 = 30, on the new edge.", {"credit_score": 690}, outcome="APPROVED"),
             D("LOAN-103", "score 40 used to approve, now referred", "credit 720 = 15 + DTI 0.41 = 25 -> 40.", {"credit_score": 720, "monthly_debt": 45366}, outcome="REFERRED"),
             D("LOAN-103", "stretched persona still referred", "Blast radius: 55.", persona=SSE, outcome="REFERRED")]),
    dict(id="E16", slug="refer-band-60", category="risk bands", file=RULES,
         edits=[("REFER_MAX_SCORE = 70", "REFER_MAX_SCORE = 60")], rule=("REFER_MAX_SCORE", "70", "60"),
         stories=["LOAN-103", "LOAN-104"], scenarios=[
             D("LOAN-103", "score 60 still referred", "credit 600 = 45 + DTI 0.35 = 15 -> 60.", {"credit_score": 600, "monthly_debt": 36366}, outcome="REFERRED"),
             D("LOAN-104", "score 65 now declined", "credit 660 = 30 + DTI 0.44 = 25 + self-employed 10 = 65.", {"monthly_debt": 50000}, persona=SSE, outcome="DECLINED"),
             D("LOAN-104", "score 75 still declined", "Unemployed thin file, 75.", persona=UTF, outcome="DECLINED"),
             D("LOAN-103", "stretched persona still referred", "Blast radius: 55.", persona=SSE, outcome="REFERRED")]),
    dict(id="E17", slug="approve-band-50", category="risk bands", file=RULES,
         edits=[("APPROVE_MAX_SCORE = 40", "APPROVE_MAX_SCORE = 50")], rule=("APPROVE_MAX_SCORE", "40", "50"),
         stories=["LOAN-101", "LOAN-103"], flaw={"wrong": 1, "outcome": "REFERRED", "why": "fixture miscounts score 50 as REFERRED"}, scenarios=[
             D("LOAN-101", "score 45 now approved", "credit 600 = 45 <= 50.", {"credit_score": 600}, outcome="APPROVED"),
             D("LOAN-101", "score 50 approved on the new edge", "credit 720 = 15 + DTI 0.41 = 25 + self-employed 10 = 50.", {"credit_score": 720, "monthly_debt": 45366, "employment_status": "SELF_EMPLOYED"}, outcome="APPROVED"),
             D("LOAN-103", "score 55 still referred", "Stretched persona, 55.", persona=SSE, outcome="REFERRED")]),
    dict(id="E18", slug="refer-band-80", category="risk bands", file=RULES,
         edits=[("REFER_MAX_SCORE = 70", "REFER_MAX_SCORE = 80")], rule=("REFER_MAX_SCORE", "70", "80"),
         stories=["LOAN-103", "LOAN-104"], scenarios=[
             D("LOAN-103", "score 75 used to decline, now referred", "Unemployed thin file, 75.", persona=UTF, outcome="REFERRED"),
             D("LOAN-103", "score 80 referred on the new edge", "credit 600 = 45 + DTI 0.41 = 25 + self-employed 10 = 80.", {"credit_score": 600, "monthly_debt": 45366, "employment_status": "SELF_EMPLOYED"}, outcome="REFERRED"),
             D("LOAN-104", "score 90 still declined", "credit 600 = 45 + DTI 0.35 = 15 + unemployed 30 = 90.", {"credit_score": 600, "monthly_debt": 36366, "employment_status": "UNEMPLOYED"}, outcome="DECLINED")]),
    # ---------------------------------------------------------------- risk points
    dict(id="E19", slug="self-employed-20", category="self-employed points", file=RULES,
         edits=[('score += 10\n        reasons.append("self-employed income")', 'score += 20\n        reasons.append("self-employed income")')],
         rule=("self-employed points", "10", "20"), stories=["LOAN-101", "LOAN-103"],
         flaw={"invalid_twice": True, "why": "fixture never returns valid JSON: the case must fail loudly"}, scenarios=[
             D("LOAN-103", "credit 690 self-employed now referred", "30 + 20 = 50.", {"credit_score": 690, "employment_status": "SELF_EMPLOYED"}, outcome="REFERRED"),
             D("LOAN-101", "credit 690 salaried still approved", "30.", {"credit_score": 690}, outcome="APPROVED"),
             D("LOAN-103", "stretched persona referred at 65", "30 + 15 + 20 = 65.", persona=SSE, outcome="REFERRED")]),
    dict(id="E20", slug="self-employed-15", category="self-employed points", file=RULES,
         edits=[('score += 10\n        reasons.append("self-employed income")', 'score += 15\n        reasons.append("self-employed income")')],
         rule=("self-employed points", "10", "15"), stories=["LOAN-101", "LOAN-103"],
         flaw={"story_miss": "LOAN-101", "why": "context-reader fixture names only LOAN-103"}, scenarios=[
             D("LOAN-103", "credit 690 self-employed now referred", "30 + 15 = 45.", {"credit_score": 690, "employment_status": "SELF_EMPLOYED"}, outcome="REFERRED"),
             D("LOAN-101", "credit 720 self-employed approved", "15 + 15 = 30.", {"credit_score": 720, "employment_status": "SELF_EMPLOYED"}, outcome="APPROVED"),
             D("LOAN-103", "stretched persona referred at 60", "30 + 15 + 15 = 60.", persona=SSE, outcome="REFERRED")]),
    dict(id="E21", slug="self-employed-0", category="self-employed points", file=RULES,
         edits=[('score += 10\n        reasons.append("self-employed income")', 'score += 0\n        reasons.append("self-employed income")')],
         rule=("self-employed points", "10", "0"), stories=["LOAN-101", "LOAN-103"], scenarios=[
             D("LOAN-101", "score 50 drops to 40 and is approved", "720 = 15 + DTI 0.41 = 25 + self-employed 0 = 40.", {"credit_score": 720, "monthly_debt": 45366, "employment_status": "SELF_EMPLOYED"}, outcome="APPROVED"),
             D("LOAN-103", "stretched persona referred at 45", "30 + 15 + 0 = 45.", persona=SSE, outcome="REFERRED"),
             D("LOAN-103", "credit 600 self-employed referred", "45 + 0 = 45.", {"credit_score": 600, "employment_status": "SELF_EMPLOYED"}, outcome="REFERRED")]),
    dict(id="E22", slug="unemployed-40", category="risk points", file=RULES,
         edits=[('score += 30\n        reasons.append("no current employment")', 'score += 40\n        reasons.append("no current employment")')],
         rule=("unemployed points", "30", "40"), stories=["LOAN-103", "LOAN-104"], scenarios=[
             D("LOAN-103", "strong but unemployed now referred", "5 + 40 = 45.", {"employment_status": "UNEMPLOYED"}, outcome="REFERRED"),
             D("LOAN-104", "thin file still declined at 85", "45 + 40 = 85.", persona=UTF, outcome="DECLINED"),
             D("LOAN-103", "credit 720 unemployed referred", "15 + 40 = 55.", {"credit_score": 720, "employment_status": "UNEMPLOYED"}, outcome="REFERRED")]),
    dict(id="E23", slug="top-credit-band-760", category="risk points", file=RULES,
         edits=[("if app.credit_score >= 750:", "if app.credit_score >= 760:")], rule=("top credit band", ">= 750", ">= 760"),
         stories=["LOAN-101", "LOAN-103"], scenarios=[
             D("LOAN-103", "credit 755 drops a band and is referred", "755 now = 15 + DTI 0.41 = 25 + self-employed 10 = 50.", {"credit_score": 755, "monthly_debt": 45366, "employment_status": "SELF_EMPLOYED"}, outcome="REFERRED"),
             D("LOAN-101", "credit 760 keeps the top band", "5 + 25 + 10 = 40.", {"credit_score": 760, "monthly_debt": 45366, "employment_status": "SELF_EMPLOYED"}, outcome="APPROVED"),
             blast()]),
    # ---------------------------------------------------------------- payments: amount limits + idempotency
    dict(id="P24", slug="max-payment-500k", category="payment amount limits", file=LEDGER,
         edits=[("    private final Map<String, Payment> paymentsById",
                 "    /** Largest single payment accepted, in minor units (500,000.00). */\n    public static final long MAX_PAYMENT_MINOR = 50_000_000L;\n\n    private final Map<String, Payment> paymentsById"),
                ('        if (amountMinor <= 0) throw new LedgerException(400, "amountMinor must be positive");',
                 '        if (amountMinor <= 0) throw new LedgerException(400, "amountMinor must be positive");\n'
                 '        if (amountMinor > MAX_PAYMENT_MINOR) throw new LedgerException(400, "amountMinor exceeds " + MAX_PAYMENT_MINOR);')],
         rule=("MAX_PAYMENT_MINOR", "none", "50000000"), stories=["LOAN-202", "LOAN-201"], scenarios=[
             L("LOAN-202", "payment one above the cap is rejected", "50,000,001 > cap -> 400, nothing posted.",
               [post("APP-1", 50_000_001, "UTR-1", "INVALID_400"), recon([], "MATCHED")], [(0, ("op", "amount_minor", "expect"))], kind="technical"),
             L("LOAN-201", "payment exactly at the cap posts", "Cap is inclusive.",
               [post("APP-1", 50_000_000, "UTR-1", "CREATED"), post("APP-1", 50_000_000, "UTR-1", "REPLAYED")], [(0, ("op", "amount_minor", "expect"))]),
             L("LOAN-201", "small payments unaffected", "Blast radius.", [post("APP-1", 100, "UTR-1", "CREATED")], [(0, ("op", "amount_minor", "expect"))])]),
    dict(id="P25", slug="min-payment-100", category="payment amount limits", file=LEDGER,
         edits=[('        if (amountMinor <= 0) throw new LedgerException(400, "amountMinor must be positive");',
                 '        if (amountMinor < 100) throw new LedgerException(400, "amountMinor must be at least 100");')],
         rule=("minimum payment (minor units)", "1", "100"), stories=["LOAN-202", "LOAN-201"], scenarios=[
             L("LOAN-202", "99 minor units rejected", "One below the new minimum.", [post("APP-1", 99, "UTR-1", "INVALID_400")], [(0, ("op", "amount_minor", "expect"))], kind="technical"),
             L("LOAN-201", "100 minor units posts", "On the minimum.", [post("APP-1", 100, "UTR-1", "CREATED")], [(0, ("op", "amount_minor", "expect"))]),
             L("LOAN-202", "zero still rejected", "Regression guard for the old rule.", [post("APP-1", 0, "UTR-1", "INVALID_400")], [(0, ("op", "amount_minor", "expect"))], kind="technical")]),
    dict(id="P26", slug="reference-normalised", category="payments idempotency", file=LEDGER,
         edits=[('        if (amountMinor <= 0) throw new LedgerException(400, "amountMinor must be positive");\n',
                 '        if (amountMinor <= 0) throw new LedgerException(400, "amountMinor must be positive");\n'
                 '        reference = reference.trim().toUpperCase(); // bank feeds vary case and padding\n')],
         rule=("idempotency key", "reference as sent", "reference trimmed + upper-cased"), stories=["LOAN-201", "LOAN-202"],
         flaw={"invalid_first": "extra_field", "why": "first reply adds a 'confidence' field; schema rejects it, retry fixes it"}, scenarios=[
             L("LOAN-201", "lower-case padded replay is idempotent", "'utr-1 ' normalises to UTR-1 -> replay, no double booking.",
               [post("APP-1", 100, "UTR-1", "CREATED"), post("APP-1", 100, "utr-1 ", "REPLAYED")], [(1, ("op", "reference", "expect"))]),
             L("LOAN-202", "normalised reference with a new amount conflicts", "Same key, different amount -> 409.",
               [post("APP-1", 100, "UTR-1", "CREATED"), post("APP-1", 999, "utr-1", "CONFLICT_409")], [(1, ("op", "reference", "expect"))], kind="technical"),
             L("LOAN-201", "distinct references still post separately", "Blast radius.",
               [post("APP-1", 100, "UTR-1", "CREATED"), post("APP-1", 100, "UTR-2", "CREATED")], [(1, ("op", "reference", "expect"))])]),
    dict(id="P27", slug="replay-ignores-loan-id", category="payments idempotency", file=LEDGER,
         edits=[("            if (existing.amountMinor() != amountMinor || !existing.loanId().equals(loanId)) {",
                 "            if (existing.amountMinor() != amountMinor) { // reference is authoritative; loanId may be mis-keyed")],
         rule=("conflict condition", "amount or loanId differs", "amount differs"), stories=["LOAN-201", "LOAN-202"], scenarios=[
             L("LOAN-201", "same reference, other loan id replays", "Only the amount decides a conflict now.",
               [post("APP-1", 100, "UTR-1", "CREATED"), post("APP-2", 100, "UTR-1", "REPLAYED")], [(1, ("op", "loan_id", "expect"))]),
             L("LOAN-202", "same reference, other amount still conflicts", "Regression guard.",
               [post("APP-1", 100, "UTR-1", "CREATED"), post("APP-1", 999, "UTR-1", "CONFLICT_409")], [(1, ("op", "amount_minor", "expect"))], kind="technical")]),
    # ---------------------------------------------------------------- reconciliation
    dict(id="P28", slug="recon-tolerance-100", category="recon", file=LEDGER,
         edits=[("    private final Map<String, Payment> paymentsById",
                 "    /** Statement amounts within this many minor units of the ledger count as matched (bank rounding/fees). */\n"
                 "    public static final long RECON_TOLERANCE_MINOR = 100L;\n\n    private final Map<String, Payment> paymentsById"),
                ("            } else if (p.amountMinor() != line.amountMinor()) {",
                 "            } else if (Math.abs(p.amountMinor() - line.amountMinor()) > RECON_TOLERANCE_MINOR) {")],
         rule=("RECON_TOLERANCE_MINOR", "0", "100"), stories=["LOAN-203"], scenarios=[
             L("LOAN-203", "difference of 100 is matched", "On the tolerance.",
               [post("APP-1", 10000, "UTR-1", "CREATED"), recon([("UTR-1", 10100)], "MATCHED", matched=["UTR-1"])], [(1, ("op", "expect.status", "expect.matched#"))]),
             L("LOAN-203", "difference of 101 is a mismatch", "One past the tolerance.",
               [post("APP-1", 10000, "UTR-1", "CREATED"), recon([("UTR-1", 9899)], "BREAKS_FOUND", amount_mismatches=["UTR-1"])], [(1, ("op", "expect.status", "expect.amount_mismatches#"))]),
             L("LOAN-203", "missing lines still break", "Tolerance is for amounts only.",
               [post("APP-1", 100, "UTR-1", "CREATED"), recon([("UTR-9", 50)], "BREAKS_FOUND", missing_in_ledger=["UTR-9"])], [(1, ("op", "expect.status", "expect.missing_in_ledger#"))])]),
    dict(id="P29", slug="recon-pending-not-a-break", category="recon", file=LEDGER,
         edits=[("        boolean clean = missingInLedger.isEmpty() && missingInStatement.isEmpty() && mismatches.isEmpty() && balanced;",
                 "        // Booked but not yet on the statement is timing, not a break (it is still reported).\n"
                 "        boolean clean = missingInLedger.isEmpty() && mismatches.isEmpty() && balanced;")],
         rule=("missingInStatement breaks the day", "yes", "no (reported only)"), stories=["LOAN-203"], scenarios=[
             L("LOAN-203", "payment not yet on statement does not break", "Pending is reported but the day is MATCHED.",
               [post("APP-1", 100, "UTR-1", "CREATED"), post("APP-2", 200, "UTR-2", "CREATED"),
                recon([("UTR-1", 100)], "MATCHED", missing_in_statement=["UTR-2"])], [(2, ("op", "expect.status", "expect.missing_in_statement#"))]),
             L("LOAN-203", "unknown statement line still breaks", "missingInLedger is still a break.",
               [post("APP-1", 100, "UTR-1", "CREATED"), recon([("UTR-1", 100), ("UTR-9", 50)], "BREAKS_FOUND", missing_in_ledger=["UTR-9"])], [(1, ("op", "expect.status", "expect.missing_in_ledger#"))]),
             L("LOAN-203", "amount mismatch still breaks", "Regression guard.",
               [post("APP-1", 100, "UTR-1", "CREATED"), recon([("UTR-1", 150)], "BREAKS_FOUND", amount_mismatches=["UTR-1"])], [(1, ("op", "expect.status", "expect.amount_mismatches#"))])]),
    dict(id="P30", slug="recon-case-insensitive", category="recon", file=LEDGER,
         edits=[("            Payment p = paymentsByReference.get(line.reference());",
                 "            Payment p = paymentsByReference.get(line.reference().trim().toUpperCase());"),
                ("        Set<String> onStatement = statement.stream().map(StatementLine::reference).collect(Collectors.toSet());",
                 "        Set<String> onStatement = statement.stream().map(l -> l.reference().trim().toUpperCase()).collect(Collectors.toSet());")],
         rule=("statement reference matching", "exact", "trimmed + upper-cased"), stories=["LOAN-203"], scenarios=[
             L("LOAN-203", "lower-case statement line matches", "'utr-1' on the statement matches ledger UTR-1.",
               [post("APP-1", 100, "UTR-1", "CREATED"), recon([("utr-1", 100)], "MATCHED", matched=["utr-1"], missing_in_statement=[])], [(1, ("op", "expect.status", "expect.matched#"))]),
             L("LOAN-203", "unknown reference still missing in ledger", "Normalising does not invent matches.",
               [post("APP-1", 100, "UTR-1", "CREATED"), recon([("UTR-1", 100), ("utr-9", 5)], "BREAKS_FOUND", missing_in_ledger=["utr-9"])], [(1, ("op", "expect.status", "expect.missing_in_ledger#"))])]),
]


def make_diff(path: str, edits: list[tuple[str, str]]) -> str:
    before = (ROOT / path).read_text()
    after = before
    for old, new in edits:
        if after.count(old) != 1:
            raise SystemExit(f"{path}: snippet must occur exactly once: {old[:60]!r}")
        after = after.replace(old, new)
    body = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{path}", f"b/{path}", n=3))
    return f"diff --git a/{path} b/{path}\n{body}"


def effective(s: dict) -> dict:
    p = PERSONAS[s["persona"]]
    return {"applicant": {**p["applicant"], **s["overrides"]["applicant"]}, "loan": {**p["loan"], **s["overrides"]["loan"]}}


def probes(scen: list[dict]) -> list[dict]:
    out = []
    for s in scen:
        if s["target"] == "decision" and s["_probe"]:
            eff = effective(s)
            where = {f"input.{sec}.{k}": eff[sec][k] for sec in ("applicant", "loan") for k in s["overrides"][sec]}
            where["input.applicant.credit_score"] = eff["applicant"]["credit_score"]
            where["input.applicant.employment_status"] = eff["applicant"]["employment_status"]
            where["expect.outcome"] = s["expect"]["outcome"]
            out.append({"name": s["title"], "target": "decision", "where": where})
        elif s["target"] == "ledger":
            for idx, keys in s["_ledger_probes"]:
                st = s["steps"][idx]
                where = {}
                for k in keys:
                    if k.endswith("#"):
                        where[k] = len(st["expect"].get(k[len("expect."):-1], []))
                    elif k.startswith("expect."):
                        where[k] = st["expect"][k[len("expect."):]]
                    else:
                        where[k] = st[k]
                out.append({"name": s["title"], "target": "ledger", "step": where})
    return out


def clean(s: dict, i: int) -> dict:
    s = {k: v for k, v in s.items() if not k.startswith("_")}
    return {"id": f"SCN-{i:03d}", **s}


def build(c: dict) -> dict:
    flaw = c.get("flaw") or {}
    scen = [s for i, s in enumerate(c["scenarios"]) if i != flaw.get("drop")]
    final = [clean(json.loads(json.dumps(s)), i + 1) for i, s in enumerate(scen)]
    if "wrong" in flaw:
        final[flaw["wrong"]]["expect"]["outcome"] = flaw["outcome"]
    name, old, new = c["rule"]
    good = {"change_summary": f"{name}: {old} -> {new}.", "scenarios": final}
    if flaw.get("invalid_first") == "prose":
        sw = ["Here are the scenarios you asked for: " + json.dumps(good)[:120], good]
    elif flaw.get("invalid_first") == "extra_field":
        bad = json.loads(json.dumps(good))
        bad["scenarios"][0]["confidence"] = "high"
        sw = [bad, good]
    elif flaw.get("invalid_twice"):
        bad = json.loads(json.dumps(good))
        bad["scenarios"][0]["story_id"] = "STORY-1"
        sw = ["Sure! " + json.dumps(good)[:80], bad]
    else:
        sw = good
    stories = c["stories"] + c.get("extra_stories", [])
    ctx_stories = [s for s in stories if s != flaw.get("story_miss")]
    return {
        "id": f"{c['id']}-{c['slug']}",
        "category": c["category"],
        "description": f"{name} changes from {old} to {new} in {c['file'].split('/')[-1]}.",
        "diff": make_diff(c["file"], c["edits"]),
        "expected": {"stories": c["stories"], "probes": probes(c["scenarios"]),
                     **({"pipeline_error": "scenario-writer returned invalid output"} if flaw.get("invalid_twice") else {})},
        "fixture_flaw": flaw.get("why"),
        "dry_run": {
            "_note": "SYNTHETIC stand-in responses built by evals/make_cases.py, not captured from Claude.",
            "context-reader": {"changed_files": [c["file"]], "rule_changes": [{"name": name, "old": old, "new": new}],
                               "affected_stories": ctx_stories, "notes": f"{name}: {old} -> {new}."},
            "scenario-writer": sw,
            "evidence-packer": {"headline": f"Fixture narrative for {c['id']} ({name}); see results for real counts.",
                                "risk_notes": ["Synthetic eval fixture: narrative is not graded."],
                                # Always MERGE: the code guardrail must turn it into HOLD whenever a test fails.
                                "recommendation": "MERGE"},
            "pr-raiser": {"branch": f"regression/{c['id'].lower()}-{c['slug']}", "title": f"{name}: {old} -> {new}"[:72],
                          "body": f"Eval case {c['id']}: {name} {old} -> {new}. See the evidence summary.", "draft": True},
        },
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    ids = set()
    for c in CASES:
        case = build(c)
        assert case["id"] not in ids
        ids.add(case["id"])
        (OUT / f"{case['id']}.json").write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(CASES)} cases to {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()

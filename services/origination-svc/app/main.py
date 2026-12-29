"""origination-svc: loan application intake + automated decision.

Endpoints
  POST /applications        submit an application, get a decision back
  GET  /applications/{id}   fetch a stored application + decision
  GET  /health              liveness probe

Storage is in-memory for M1 (a dict behind a lock). M9 swaps it for DynamoDB
(PK=APP#<id>) without touching rules.py.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import rules

app = FastAPI(title="origination-svc", version="0.1.0")

# The UI dev server proxies /api, but allow direct calls during local dev too.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class Applicant(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    age: int = Field(ge=0, le=120)
    annual_income: int = Field(gt=0, description="Gross annual income, whole currency units")
    monthly_debt: int = Field(ge=0, description="Existing monthly debt repayments")
    credit_score: int = Field(ge=300, le=900)
    employment_status: Literal["SALARIED", "SELF_EMPLOYED", "UNEMPLOYED"]


class LoanRequest(BaseModel):
    amount: int = Field(gt=0)
    term_months: int = Field(gt=0, le=600)
    purpose: Literal["HOME", "AUTO", "PERSONAL", "EDUCATION", "BUSINESS"]


class ApplicationIn(BaseModel):
    applicant: Applicant
    loan: LoanRequest


class DecisionOut(BaseModel):
    outcome: Literal["APPROVED", "REFERRED", "DECLINED"]
    risk_score: int | None
    dti: float
    emi: int
    policy_failures: list[str]
    reasons: list[str]


class ApplicationOut(BaseModel):
    id: str
    created_at: str
    applicant: Applicant
    loan: LoanRequest
    decision: DecisionOut


_store: dict[str, ApplicationOut] = {}
_lock = threading.Lock()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "UP"}


@app.post("/applications", status_code=201, response_model=ApplicationOut)
def submit_application(body: ApplicationIn) -> ApplicationOut:
    a, l = body.applicant, body.loan
    d = rules.decide(
        rules.ApplicationInput(
            age=a.age,
            annual_income=a.annual_income,
            monthly_debt=a.monthly_debt,
            credit_score=a.credit_score,
            employment_status=a.employment_status,
            amount=l.amount,
            term_months=l.term_months,
        )
    )
    record = ApplicationOut(
        id=f"APP-{uuid.uuid4().hex[:10].upper()}",
        created_at=datetime.now(timezone.utc).isoformat(),
        applicant=a,
        loan=l,
        decision=DecisionOut(**d.__dict__),
    )
    with _lock:
        _store[record.id] = record
    return record


@app.get("/applications/{app_id}", response_model=ApplicationOut)
def get_application(app_id: str) -> ApplicationOut:
    with _lock:
        record = _store.get(app_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"application {app_id} not found")
    return record

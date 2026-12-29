"""In-process API tests (FastAPI TestClient). Karate covers the same contract over real HTTP."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

GOOD = {
    "applicant": {
        "name": "Asha Rao",
        "age": 32,
        "annual_income": 1_800_000,
        "monthly_debt": 10_000,
        "credit_score": 780,
        "employment_status": "SALARIED",
    },
    "loan": {"amount": 500_000, "term_months": 36, "purpose": "PERSONAL"},
}


@pytest.mark.story("LOAN-105")
@pytest.mark.technical
def test_health():
    assert client.get("/health").json() == {"status": "UP"}


@pytest.mark.story("LOAN-105")
@pytest.mark.technical
def test_submit_then_get_round_trip():
    created = client.post("/applications", json=GOOD)
    assert created.status_code == 201
    body = created.json()
    assert body["id"].startswith("APP-")
    assert body["decision"]["outcome"] == "APPROVED"

    fetched = client.get(f"/applications/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == body


@pytest.mark.story("LOAN-106")
@pytest.mark.technical
def test_unknown_id_is_404():
    assert client.get("/applications/APP-NOPE").status_code == 404


@pytest.mark.story("LOAN-106")
@pytest.mark.technical
def test_invalid_payload_is_422():
    bad = {**GOOD, "applicant": {**GOOD["applicant"], "credit_score": 50}}
    assert client.post("/applications", json=bad).status_code == 422

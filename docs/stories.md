# Stories

Every test carries one story tag plus `@business` or `@technical`.

| ID | Type | Story | Covered by |
|---|---|---|---|
| LOAN-101 | business | A strong applicant is approved automatically | pytest, Karate, Playwright |
| LOAN-102 | business | Any policy failure (age, credit score, amount, term, DTI) declines without scoring | pytest, Karate, Playwright |
| LOAN-103 | business | A mid-risk applicant (score 41–70) is referred to an underwriter | pytest, Karate |
| LOAN-104 | business | A high risk score (>70) declines even when policy passes | pytest, Karate |
| LOAN-105 | technical | A submitted application can be fetched by id | pytest, Karate, Playwright |
| LOAN-106 | technical | Unknown ids return 404; invalid payloads return 422; the UI shows the error | pytest, Karate, Playwright |
| LOAN-201 | business | A payment posts a balanced double entry; replays by reference are idempotent | JUnit, Karate |
| LOAN-202 | technical | Reusing a reference with different details is a 409 conflict | JUnit, Karate |
| LOAN-203 | business | Reconciliation reports matched lines, missing on either side, and amount mismatches | JUnit |

# payments-svc

- Build/test: `mvn -B test` · Run: `java -cp "target/payments-svc-0.1.0.jar:target/lib/*" lab.loanops.payments.PaymentsServer` (port 8081)
- Domain is in `Ledger.java`; `PaymentsServer.java` is only HTTP mapping. Keep business rules out of the HTTP layer.
- Every payment = one DEBIT CASH + one CREDIT LOAN_RECEIVABLE of the same amount. `reference` is the idempotency key.

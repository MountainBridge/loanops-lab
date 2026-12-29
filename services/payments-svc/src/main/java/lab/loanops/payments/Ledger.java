package lab.loanops.payments;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;

/**
 * In-memory double-entry ledger for loan repayments.
 *
 * <p>Every payment posts exactly two entries of equal amount:
 * DEBIT CASH (money arrived) and CREDIT LOAN_RECEIVABLE (customer owes less).
 * So total debits must always equal total credits; {@link #trialBalance()} checks that.
 *
 * <p>Amounts are {@code long} minor units (e.g. paise/cents): never floating point for money.
 * The payment {@code reference} is the idempotency key: re-posting the same reference with the
 * same amount returns the original payment instead of double-booking it.
 *
 * <p>Methods are synchronized: fine for an M1 single-instance service. M9 moves this to
 * DynamoDB with a conditional write on the reference.
 */
public final class Ledger {

    public enum Account { CASH, LOAN_RECEIVABLE }

    public enum Side { DEBIT, CREDIT }

    public record Payment(String id, String loanId, long amountMinor, String reference, Instant receivedAt) {}

    public record Entry(String id, String paymentId, String loanId, Account account, Side side, long amountMinor) {}

    public record StatementLine(String reference, long amountMinor) {}

    public record Mismatch(String reference, long ledgerAmountMinor, long statementAmountMinor) {}

    public record ReconciliationReport(
            String status,
            List<String> matched,
            List<String> missingInLedger,
            List<String> missingInStatement,
            List<Mismatch> amountMismatches,
            boolean ledgerBalanced) {}

    /** Result of posting: {@code created=false} means an idempotent replay. */
    public record PostResult(Payment payment, List<Entry> entries, boolean created) {}

    /** Thrown for business-rule violations; the HTTP layer maps these to 4xx. */
    public static final class LedgerException extends RuntimeException {
        public final int status;

        public LedgerException(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private final Map<String, Payment> paymentsById = new LinkedHashMap<>();
    private final Map<String, Payment> paymentsByReference = new LinkedHashMap<>();
    private final List<Entry> entries = new ArrayList<>();

    public synchronized PostResult postPayment(String loanId, long amountMinor, String reference) {
        if (loanId == null || loanId.isBlank()) throw new LedgerException(400, "loanId is required");
        if (reference == null || reference.isBlank()) throw new LedgerException(400, "reference is required");
        if (amountMinor <= 0) throw new LedgerException(400, "amountMinor must be positive");

        Payment existing = paymentsByReference.get(reference);
        if (existing != null) {
            if (existing.amountMinor() != amountMinor || !existing.loanId().equals(loanId)) {
                throw new LedgerException(409, "reference " + reference + " already used with different details");
            }
            return new PostResult(existing, entriesFor(existing.id()), false);
        }

        Payment p = new Payment(newId("PAY"), loanId, amountMinor, reference, Instant.now());
        Entry debit = new Entry(newId("LE"), p.id(), loanId, Account.CASH, Side.DEBIT, amountMinor);
        Entry credit = new Entry(newId("LE"), p.id(), loanId, Account.LOAN_RECEIVABLE, Side.CREDIT, amountMinor);
        paymentsById.put(p.id(), p);
        paymentsByReference.put(reference, p);
        entries.add(debit);
        entries.add(credit);
        return new PostResult(p, List.of(debit, credit), true);
    }

    public synchronized Optional<Payment> payment(String id) {
        return Optional.ofNullable(paymentsById.get(id));
    }

    public synchronized List<Entry> entries(String loanIdOrNull) {
        return entries.stream()
                .filter(e -> loanIdOrNull == null || e.loanId().equals(loanIdOrNull))
                .toList();
    }

    /** Sum of credits to LOAN_RECEIVABLE for a loan = total repaid so far. */
    public synchronized long totalRepaidMinor(String loanId) {
        return entries.stream()
                .filter(e -> e.loanId().equals(loanId) && e.account() == Account.LOAN_RECEIVABLE && e.side() == Side.CREDIT)
                .mapToLong(Entry::amountMinor)
                .sum();
    }

    public synchronized boolean trialBalance() {
        long debits = entries.stream().filter(e -> e.side() == Side.DEBIT).mapToLong(Entry::amountMinor).sum();
        long credits = entries.stream().filter(e -> e.side() == Side.CREDIT).mapToLong(Entry::amountMinor).sum();
        return debits == credits;
    }

    /**
     * Match a bank statement against posted payments by reference.
     * MATCHED only when every line matches, nothing is missing on either side and the ledger balances.
     */
    public synchronized ReconciliationReport reconcile(List<StatementLine> statement) {
        List<String> matched = new ArrayList<>();
        List<String> missingInLedger = new ArrayList<>();
        List<Mismatch> mismatches = new ArrayList<>();

        for (StatementLine line : statement) {
            Payment p = paymentsByReference.get(line.reference());
            if (p == null) {
                missingInLedger.add(line.reference());
            } else if (p.amountMinor() != line.amountMinor()) {
                mismatches.add(new Mismatch(line.reference(), p.amountMinor(), line.amountMinor()));
            } else {
                matched.add(line.reference());
            }
        }

        Set<String> onStatement = statement.stream().map(StatementLine::reference).collect(Collectors.toSet());
        List<String> missingInStatement = paymentsByReference.keySet().stream()
                .filter(ref -> !onStatement.contains(ref))
                .toList();

        boolean balanced = trialBalance();
        boolean clean = missingInLedger.isEmpty() && missingInStatement.isEmpty() && mismatches.isEmpty() && balanced;
        return new ReconciliationReport(
                clean ? "MATCHED" : "BREAKS_FOUND", matched, missingInLedger, missingInStatement, mismatches, balanced);
    }

    private List<Entry> entriesFor(String paymentId) {
        return entries.stream().filter(e -> e.paymentId().equals(paymentId)).toList();
    }

    private static String newId(String prefix) {
        return prefix + "-" + UUID.randomUUID().toString().replace("-", "").substring(0, 10).toUpperCase();
    }
}

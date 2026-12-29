package lab.loanops.payments;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.util.List;
import org.junit.Test;

public class LedgerTest {

    @Test
    @Story(value = "LOAN-201", kind = "business")
    public void paymentPostsBalancedDoubleEntry() {
        Ledger l = new Ledger();
        var r = l.postPayment("APP-1", 25_000_00L, "UTR-001");
        assertTrue(r.created());
        assertEquals(2, r.entries().size());
        assertEquals(Ledger.Side.DEBIT, r.entries().get(0).side());
        assertEquals(Ledger.Account.CASH, r.entries().get(0).account());
        assertEquals(Ledger.Side.CREDIT, r.entries().get(1).side());
        assertEquals(Ledger.Account.LOAN_RECEIVABLE, r.entries().get(1).account());
        assertTrue(l.trialBalance());
        assertEquals(25_000_00L, l.totalRepaidMinor("APP-1"));
    }

    @Test
    @Story(value = "LOAN-201", kind = "business")
    public void sameReferenceIsIdempotent() {
        Ledger l = new Ledger();
        var first = l.postPayment("APP-1", 100L, "UTR-001");
        var replay = l.postPayment("APP-1", 100L, "UTR-001");
        assertFalse(replay.created());
        assertEquals(first.payment().id(), replay.payment().id());
        assertEquals(2, l.entries(null).size()); // not double-booked
    }

    @Test
    @Story(value = "LOAN-202", kind = "technical")
    public void sameReferenceDifferentAmountConflicts() {
        Ledger l = new Ledger();
        l.postPayment("APP-1", 100L, "UTR-001");
        try {
            l.postPayment("APP-1", 999L, "UTR-001");
            fail("expected conflict");
        } catch (Ledger.LedgerException e) {
            assertEquals(409, e.status);
        }
    }

    @Test
    @Story(value = "LOAN-202", kind = "technical")
    public void rejectsNonPositiveAmount() {
        try {
            new Ledger().postPayment("APP-1", 0L, "UTR-001");
            fail("expected 400");
        } catch (Ledger.LedgerException e) {
            assertEquals(400, e.status);
        }
    }

    @Test
    @Story(value = "LOAN-203", kind = "business")
    public void reconciliationMatchesCleanStatement() {
        Ledger l = new Ledger();
        l.postPayment("APP-1", 100L, "UTR-1");
        l.postPayment("APP-2", 200L, "UTR-2");
        var rep = l.reconcile(List.of(new Ledger.StatementLine("UTR-1", 100L), new Ledger.StatementLine("UTR-2", 200L)));
        assertEquals("MATCHED", rep.status());
        assertEquals(List.of("UTR-1", "UTR-2"), rep.matched());
    }

    @Test
    @Story(value = "LOAN-203", kind = "business")
    public void reconciliationReportsEveryBreakType() {
        Ledger l = new Ledger();
        l.postPayment("APP-1", 100L, "UTR-1"); // amount differs on statement
        l.postPayment("APP-2", 200L, "UTR-2"); // absent from statement
        var rep = l.reconcile(List.of(
                new Ledger.StatementLine("UTR-1", 150L),
                new Ledger.StatementLine("UTR-9", 50L))); // absent from ledger
        assertEquals("BREAKS_FOUND", rep.status());
        assertEquals(List.of("UTR-9"), rep.missingInLedger());
        assertEquals(List.of("UTR-2"), rep.missingInStatement());
        assertEquals(1, rep.amountMismatches().size());
        assertEquals(100L, rep.amountMismatches().get(0).ledgerAmountMinor());
        assertTrue(rep.ledgerBalanced());
    }
}

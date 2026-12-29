/**
 * loanops-mcp: the LoanOps services as an MCP server.
 *
 *   Tools      (actions the model may take)   submit_application, get_decision, post_payment, run_recon
 *   Resources  (read-only context)            schema://loan, policy://rules
 *   Prompts    (user-invoked templates)       triage-failure
 *
 * Design rules (these are what the exam's "tool design & MCP" domain tests):
 *  - Descriptions say WHAT the tool does, WHEN to use it vs its neighbours, and what comes back.
 *  - Inputs are strict JSON schemas (zod -> JSON Schema), with units spelled out (minor units!).
 *  - A failed HTTP call is returned as `isError: true` with a structured error (category, retryable),
 *    never thrown away and never dressed up as success.
 */
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import { z } from "zod";
import { callService, type CallResult, type ServiceConfig } from "./http.js";
import { loadPolicy } from "./policy.js";

// ---------- schemas ----------

const Applicant = z
  .object({
    name: z.string().min(1).max(100).describe("Applicant full name (synthetic data only)"),
    age: z.number().int().min(0).max(120).describe("Age in whole years"),
    annual_income: z.number().int().positive().describe("Gross annual income in whole currency units"),
    monthly_debt: z.number().int().min(0).describe("Existing monthly debt repayments, whole currency units"),
    credit_score: z.number().int().min(300).max(900).describe("Bureau score, 300-900"),
    employment_status: z.enum(["SALARIED", "SELF_EMPLOYED", "UNEMPLOYED"]),
  })
  .strict();

const Loan = z
  .object({
    amount: z.number().int().positive().describe("Requested principal in whole currency units"),
    term_months: z.number().int().positive().max(600).describe("Repayment term in months"),
    purpose: z.enum(["HOME", "AUTO", "PERSONAL", "EDUCATION", "BUSINESS"]),
  })
  .strict();

const Decision = z.object({
  outcome: z.enum(["APPROVED", "REFERRED", "DECLINED"]),
  risk_score: z.number().int().nullable(),
  dti: z.number(),
  emi: z.number().int(),
  policy_failures: z.array(z.string()),
  reasons: z.array(z.string()),
});

const ApplicationRecord = z.object({
  id: z.string(),
  created_at: z.string(),
  applicant: z.record(z.string(), z.unknown()),
  loan: z.record(z.string(), z.unknown()),
  decision: Decision,
});

// ---------- result helpers ----------

function ok(summary: string, data: Record<string, unknown>): CallToolResult {
  return { content: [{ type: "text", text: `${summary}\n${JSON.stringify(data, null, 2)}` }], structuredContent: data };
}

function fail(result: Extract<CallResult, { ok: false }>, hint: string): CallToolResult {
  const e = result.error;
  const head = `${e.service} ${e.method} ${e.path} failed: ${e.status ?? "no response"} (${e.category}${e.retryable ? ", retryable" : ", do not retry unchanged"})`;
  return {
    isError: true,
    content: [{ type: "text", text: `${head}\n${hint}\n${JSON.stringify({ error: e }, null, 2)}` }],
  };
}

// ---------- server ----------

export function createServer(cfg: ServiceConfig): McpServer {
  const server = new McpServer(
    { name: "loanops-mcp", version: "0.1.0" },
    {
      instructions:
        "Tools for the LoanOps Lab mock lending platform (synthetic data). Origination: submit_application, " +
        "get_decision. Servicing: post_payment, run_recon. Read policy://rules before predicting a decision and " +
        "schema://loan before building a payload. Money in payments is integer MINOR units (1 unit = 100 minor).",
    },
  );

  server.registerTool(
    "submit_application",
    {
      title: "Submit loan application",
      description:
        "Create a NEW loan application in origination-svc and return its automated decision " +
        "(APPROVED / REFERRED / DECLINED) with risk_score, DTI, EMI, failed policy codes and reasons. " +
        "Each call creates a new application id, so do not call it to re-check an existing one; use " +
        "get_decision for that. Validation errors (HTTP 422) come back as isError with the field that failed.",
      inputSchema: { applicant: Applicant, loan: Loan },
      outputSchema: ApplicationRecord.shape,
      annotations: { readOnlyHint: false, idempotentHint: false, openWorldHint: false },
    },
    async ({ applicant, loan }) => {
      const r = await callService(cfg, "origination-svc", "POST", "/applications", { applicant, loan });
      if (!r.ok) return fail(r, "Check the payload against schema://loan and fix the field named in detail.");
      const rec = ApplicationRecord.parse(r.body);
      return ok(`Application ${rec.id}: ${rec.decision.outcome} (risk_score ${rec.decision.risk_score ?? "n/a"})`, rec);
    },
  );

  server.registerTool(
    "get_decision",
    {
      title: "Get application decision",
      description:
        "Fetch a previously submitted application and its stored decision by id (format APP-XXXXXXXXXX). " +
        "Read-only; safe to repeat. Use this to verify what was persisted, not to score a new applicant. " +
        "Unknown ids return isError with category not_found.",
      inputSchema: {
        application_id: z.string().regex(/^APP-[A-Z0-9]+$/).describe("Id returned by submit_application, e.g. APP-1A2B3C4D5E"),
      },
      outputSchema: ApplicationRecord.shape,
      annotations: { readOnlyHint: true, idempotentHint: true, openWorldHint: false },
    },
    async ({ application_id }) => {
      const r = await callService(cfg, "origination-svc", "GET", `/applications/${encodeURIComponent(application_id)}`);
      if (!r.ok) return fail(r, "Make sure the id came from submit_application in this environment (storage is in-memory).");
      const rec = ApplicationRecord.parse(r.body);
      return ok(`Application ${rec.id}: ${rec.decision.outcome}`, rec);
    },
  );

  server.registerTool(
    "post_payment",
    {
      title: "Post a repayment",
      description:
        "Post a loan repayment to payments-svc. Books one DEBIT CASH + one CREDIT LOAN_RECEIVABLE of the same " +
        "amount. `reference` is the idempotency key: replaying the same reference + amount returns the original " +
        "payment (created=false) without double-booking; the same reference with a different amount or loan is " +
        "isError category conflict (HTTP 409). Amount is integer MINOR units (15,000.00 = 1500000).",
      inputSchema: {
        loan_id: z.string().min(1).describe("Loan / application id the payment belongs to"),
        amount_minor: z.number().int().positive().describe("Amount in minor units (paise/cents). Never a decimal."),
        reference: z.string().min(1).max(64).describe("Bank transaction reference (e.g. UTR-...), unique per payment"),
      },
      annotations: { readOnlyHint: false, idempotentHint: true, openWorldHint: false },
    },
    async ({ loan_id, amount_minor, reference }) => {
      const r = await callService<Record<string, unknown>>(cfg, "payments-svc", "POST", "/payments", {
        loanId: loan_id,
        amountMinor: amount_minor,
        reference,
      });
      if (!r.ok) return fail(r, "A conflict means this reference was already used with different details; use a new reference.");
      const created = r.status === 201;
      return ok(created ? `Payment posted (${reference})` : `Idempotent replay: ${reference} was already posted`, {
        created,
        ...r.body,
      });
    },
  );

  server.registerTool(
    "run_recon",
    {
      title: "Reconcile ledger vs bank statement",
      description:
        "Reconcile the payments ledger against a bank statement. Returns status MATCHED or BREAKS_FOUND with " +
        "matched references, missingInLedger (on statement, not booked), missingInStatement (booked, not on " +
        "statement), amountMismatches, and whether the ledger trial balance is balanced. Read-only: it never " +
        "changes the ledger. Note it compares against the WHOLE ledger, so payments from other runs show up as " +
        "missingInStatement.",
      inputSchema: {
        statement: z
          .array(
            z.object({
              reference: z.string().min(1),
              amount_minor: z.number().int().describe("Statement amount in minor units"),
            }).strict(),
          )
          .describe("Bank statement lines to reconcile"),
      },
      annotations: { readOnlyHint: true, idempotentHint: true, openWorldHint: false },
    },
    async ({ statement }) => {
      const r = await callService<Record<string, unknown>>(cfg, "payments-svc", "POST", "/reconciliation", {
        statement: statement.map((l) => ({ reference: l.reference, amountMinor: l.amount_minor })),
      });
      if (!r.ok) return fail(r, "Check every line has a reference and an integer amount_minor.");
      return ok(`Reconciliation: ${String(r.body.status)}`, r.body);
    },
  );

  // ---------- resources ----------

  server.registerResource(
    "loan-schema",
    "schema://loan",
    {
      title: "Loan API schemas",
      description: "Request/response JSON schemas for origination-svc (live from /openapi.json) and payments-svc",
      mimeType: "application/json",
    },
    async (uri) => {
      const r = await callService<{ components?: { schemas?: Record<string, unknown> } }>(cfg, "origination-svc", "GET", "/openapi.json");
      if (!r.ok) throw new Error(`schema://loan needs origination-svc: ${JSON.stringify(r.error.detail)}`);
      const doc = {
        origination: { source: `${cfg.originationUrl}/openapi.json`, schemas: r.body.components?.schemas ?? {} },
        payments: {
          source: "hand-written (payments-svc has no OpenAPI yet)",
          "POST /payments": {
            request: { loanId: "string", amountMinor: "integer >0 (minor units)", reference: "string, idempotency key" },
            responses: { 201: "new payment + 2 ledger entries", 200: "idempotent replay", 400: "bad input", 409: "reference reused with different details" },
          },
          "POST /reconciliation": {
            request: { statement: [{ reference: "string", amountMinor: "integer" }] },
            response: "status, matched, missingInLedger, missingInStatement, amountMismatches, ledgerBalanced",
          },
        },
      };
      return { contents: [{ uri: uri.href, mimeType: "application/json", text: JSON.stringify(doc, null, 2) }] };
    },
  );

  server.registerResource(
    "policy-rules",
    "policy://rules",
    {
      title: "Decision policy",
      description: "Policy gates, risk-score points and decision bands, parsed from origination-svc rules.py",
      mimeType: "application/json",
    },
    async (uri) => ({
      contents: [{ uri: uri.href, mimeType: "application/json", text: JSON.stringify(await loadPolicy(), null, 2) }],
    }),
  );

  // ---------- prompts ----------

  server.registerPrompt(
    "triage-failure",
    {
      title: "Triage a failing regression test",
      description: "Classify a failing LoanOps test as product bug, test bug, environment or data, with evidence",
      argsSchema: {
        test_name: z.string().describe("Failing test id or title, ideally with its @LOAN-xxx tag"),
        failure_output: z.string().describe("Assertion message / stack trace / HTTP response from the failure"),
        story_id: z.string().optional().describe("Story ID if known, e.g. LOAN-103"),
      },
    },
    ({ test_name, failure_output, story_id }) => ({
      messages: [
        {
          role: "user",
          content: {
            type: "text",
            text: [
              `A LoanOps regression test failed. Triage it.`,
              ``,
              `<test>${test_name}</test>`,
              story_id ? `<story>${story_id}</story>` : ``,
              `<failure>\n${failure_output}\n</failure>`,
              ``,
              `Steps:`,
              `1. Read policy://rules and decide what the CORRECT outcome is for this input.`,
              `2. Reproduce with the tools (submit_application / get_decision / post_payment / run_recon).`,
              `3. Classify as exactly one of: PRODUCT_BUG (service disagrees with policy), TEST_BUG (test expects`,
              `   something the policy does not say), ENVIRONMENT (service unreachable / 5xx), DATA (bad fixture).`,
              `4. If a tool returns isError, report it as evidence; do not retry a validation or conflict error unchanged.`,
              ``,
              `Answer as JSON: {"classification": ..., "expected": ..., "actual": ..., "evidence": [...], "next_step": ...}`,
            ]
              .filter((l) => l !== undefined)
              .join("\n"),
          },
        },
      ],
    }),
  );

  return server;
}

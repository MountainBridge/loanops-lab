/**
 * Smoke test: real services, real MCP protocol.
 *
 * 1. Starts origination-svc (uvicorn :8000) and payments-svc (java :8081) unless they already answer
 *    /health, in which case it reuses them and leaves them running.
 * 2. Launches the built server (dist/src/index.js) as a child process and talks to it over stdio with the
 *    SDK's Client, exactly the way Claude Code does.
 * 3. Runs every tool; for each persona in data/synthetic/applicants.json asserts the expected decision.
 *
 * Story tags in titles feed tools/coverage_by_story.py.
 */
import assert from "node:assert/strict";
import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { after, before, describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const HERE = path.dirname(fileURLToPath(import.meta.url)); // dist/test
const PKG = path.resolve(HERE, "../..");
const REPO = path.resolve(PKG, "../..");
const ORIG = process.env.ORIGINATION_URL ?? "http://localhost:8000";
const PAY = process.env.PAYMENTS_URL ?? "http://localhost:8081";

type Persona = { persona: string; expect: string; applicant: Record<string, unknown>; loan: Record<string, unknown> };
const personas: Persona[] = JSON.parse(readFileSync(path.join(REPO, "data/synthetic/applicants.json"), "utf8"));

const started: ChildProcess[] = [];

async function healthy(url: string): Promise<boolean> {
  try {
    return (await fetch(`${url}/health`, { signal: AbortSignal.timeout(1000) })).ok;
  } catch {
    return false;
  }
}

async function waitFor(url: string, proc: ChildProcess, name: string) {
  for (let i = 0; i < 60; i++) {
    if (await healthy(url)) return;
    if (proc.exitCode !== null) throw new Error(`${name} exited early with ${proc.exitCode}`);
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`${name} did not become healthy at ${url}`);
}

function payClasspath(): string {
  const svc = path.join(REPO, "services/payments-svc");
  const jar = path.join(svc, "target/payments-svc-0.1.0.jar");
  if (existsSync(jar)) return `${jar}:${path.join(svc, "target/lib/*")}`;
  // Maven build absent (offline sandbox): compile with javac + local jars.
  return execFileSync(path.join(REPO, "tools/payments_offline.sh"), ["classpath"], { encoding: "utf8" }).trim().split("\n").pop()!;
}

async function startServices() {
  if (!(await healthy(ORIG))) {
    const p = spawn(process.env.PYTHON ?? "python3", ["-m", "uvicorn", "app.main:app", "--port", new URL(ORIG).port || "8000"], {
      cwd: path.join(REPO, "services/origination-svc"),
      stdio: "ignore",
    });
    started.push(p);
    await waitFor(ORIG, p, "origination-svc");
  }
  if (!(await healthy(PAY))) {
    const p = spawn("java", ["-cp", payClasspath(), "lab.loanops.payments.PaymentsServer"], {
      env: { ...process.env, PORT: new URL(PAY).port || "8081" },
      stdio: "ignore",
    });
    started.push(p);
    await waitFor(PAY, p, "payments-svc");
  }
}

async function connect(env: Record<string, string> = {}): Promise<Client> {
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [path.join(PKG, "dist/src/index.js")],
    env: { ...(process.env as Record<string, string>), ORIGINATION_URL: ORIG, PAYMENTS_URL: PAY, ...env },
    stderr: "ignore",
  });
  const client = new Client({ name: "loanops-smoke", version: "0.1.0" });
  await client.connect(transport);
  return client;
}

type ToolResult = { isError?: boolean; structuredContent?: any; content: { type: string; text?: string }[] };
const call = async (c: Client, name: string, args: Record<string, unknown>) =>
  (await c.callTool({ name, arguments: args })) as ToolResult;

describe("loanops-mcp over stdio", () => {
  let client: Client;
  const run = Date.now().toString(36).toUpperCase();

  before(async () => {
    await startServices();
    client = await connect();
  });

  after(async () => {
    await client?.close();
    for (const p of started) p.kill("SIGTERM"); // only the processes this test started
  });

  test("lists 4 tools, each with a description and an object input schema", async () => {
    const { tools } = await client.listTools();
    assert.deepEqual(tools.map((t) => t.name).sort(), ["get_decision", "post_payment", "run_recon", "submit_application"]);
    for (const t of tools) {
      assert.ok((t.description ?? "").length > 80, `${t.name} needs a real description`);
      assert.equal(t.inputSchema.type, "object");
      assert.ok(Object.keys(t.inputSchema.properties ?? {}).length > 0, `${t.name} has no input properties`);
    }
  });

  for (const p of personas) {
    test(`persona ${p.persona} -> ${p.expect} via submit_application + get_decision @LOAN-101 @LOAN-102 @LOAN-104 @LOAN-105 @business`, async () => {
      const sub = await call(client, "submit_application", { applicant: p.applicant, loan: p.loan });
      assert.ok(!sub.isError, sub.content[0]?.text);
      assert.equal(sub.structuredContent.decision.outcome, p.expect, p.persona);

      const got = await call(client, "get_decision", { application_id: sub.structuredContent.id });
      assert.ok(!got.isError, got.content[0]?.text);
      assert.deepEqual(got.structuredContent, sub.structuredContent);
    });
  }

  test("stretched persona is REFERRED with a mid-band score @LOAN-103 @business", async () => {
    const p = personas.find((x) => x.expect === "REFERRED")!;
    const sub = await call(client, "submit_application", { applicant: p.applicant, loan: p.loan });
    const s = sub.structuredContent.decision.risk_score;
    assert.ok(s > 40 && s <= 70, `score ${s}`);
  });

  test("unknown id and invalid payload come back as isError, not success @LOAN-106 @technical", async () => {
    const missing = await call(client, "get_decision", { application_id: "APP-DOESNOTEXIST" });
    assert.equal(missing.isError, true);
    assert.match(missing.content[0].text!, /404 \(not_found/);

    // credit_score 50 passes nothing: the MCP layer's own schema rejects it before HTTP.
    const bad = await call(client, "submit_application", {
      applicant: { ...personas[0].applicant, credit_score: 50 },
      loan: personas[0].loan,
    });
    assert.equal(bad.isError, true);
  });

  test("post_payment books once, replays idempotently, rejects a conflicting replay @LOAN-201 @LOAN-202 @business", async () => {
    const ref = `UTR-SMOKE-${run}-1`;
    const first = await call(client, "post_payment", { loan_id: "APP-SMOKE", amount_minor: 1_500_000, reference: ref });
    assert.ok(!first.isError, first.content[0]?.text);
    assert.equal(first.structuredContent.created, true);
    assert.deepEqual(first.structuredContent.entries.map((e: any) => e.side), ["DEBIT", "CREDIT"]);

    const replay = await call(client, "post_payment", { loan_id: "APP-SMOKE", amount_minor: 1_500_000, reference: ref });
    assert.equal(replay.structuredContent.created, false);

    const conflict = await call(client, "post_payment", { loan_id: "APP-SMOKE", amount_minor: 999, reference: ref });
    assert.equal(conflict.isError, true);
    assert.match(conflict.content[0].text!, /409 \(conflict/);
  });

  test("run_recon reports matched, missing and mismatched lines @LOAN-203 @business", async () => {
    const good = `UTR-SMOKE-${run}-2`;
    const off = `UTR-SMOKE-${run}-3`;
    await call(client, "post_payment", { loan_id: "APP-SMOKE", amount_minor: 2000, reference: good });
    await call(client, "post_payment", { loan_id: "APP-SMOKE", amount_minor: 3000, reference: off });
    const rec = await call(client, "run_recon", {
      statement: [
        { reference: good, amount_minor: 2000 },
        { reference: off, amount_minor: 3500 },
        { reference: `UTR-GHOST-${run}`, amount_minor: 10 },
      ],
    });
    assert.ok(!rec.isError, rec.content[0]?.text);
    const r = rec.structuredContent;
    assert.equal(r.status, "BREAKS_FOUND");
    assert.ok(r.matched.includes(good));
    assert.deepEqual(r.missingInLedger, [`UTR-GHOST-${run}`]);
    assert.deepEqual(r.amountMismatches, [{ reference: off, ledgerAmountMinor: 3000, statementAmountMinor: 3500 }]);
    assert.equal(r.ledgerBalanced, true);
  });

  test("resources: schema://loan from /openapi.json and policy://rules from rules.py @LOAN-102 @technical", async () => {
    const { resources } = await client.listResources();
    assert.deepEqual(resources.map((r) => r.uri).sort(), ["policy://rules", "schema://loan"]);

    const schema = JSON.parse(((await client.readResource({ uri: "schema://loan" })).contents[0] as { text: string }).text);
    assert.ok(schema.origination.schemas.ApplicationIn, "ApplicationIn schema missing");

    const policy = JSON.parse(((await client.readResource({ uri: "policy://rules" })).contents[0] as { text: string }).text);
    assert.equal(policy.tunables.MIN_CREDIT_SCORE, 580);
    assert.equal(policy.policy_gates.length, 5);
  });

  test("triage-failure prompt renders the failure into a structured instruction @LOAN-106 @technical", async () => {
    const { prompts } = await client.listPrompts();
    assert.deepEqual(prompts.map((p) => p.name), ["triage-failure"]);
    const p = await client.getPrompt({
      name: "triage-failure",
      arguments: { test_name: "mid-risk referred @LOAN-103", failure_output: "expected REFERRED got APPROVED", story_id: "LOAN-103" },
    });
    const text = (p.messages[0].content as { text: string }).text;
    assert.match(text, /expected REFERRED got APPROVED/);
    assert.match(text, /PRODUCT_BUG/);
  });

  test("a down service is an isError result with category unreachable, never a crash @LOAN-106 @technical", async () => {
    const down = await connect({ PAYMENTS_URL: "http://127.0.0.1:9", LOANOPS_HTTP_TIMEOUT_MS: "1500" });
    try {
      const r = await call(down, "run_recon", { statement: [] });
      assert.equal(r.isError, true);
      assert.match(r.content[0].text!, /unreachable/);
    } finally {
      await down.close();
    }
  });
});

/**
 * policy://rules — the live decision policy, read straight from origination-svc's rules.py.
 *
 * We parse the tunables (MIN_AGE = 18, ...) out of the Python source instead of copying them into
 * this server, so the resource can never drift from the code the service actually runs. That is the
 * point of a *resource*: read-only context the model can pull in, sourced from the truth.
 */
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

export function repoRoot(env: NodeJS.ProcessEnv = process.env): string {
  if (env.LOANOPS_REPO) return env.LOANOPS_REPO;
  // dist/src/policy.js -> mcp/loanops-mcp/dist/src -> up 4 = repo root
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../..");
}

export interface PolicyRules {
  source: string;
  tunables: Record<string, number>;
  policy_gates: { code: string; rule: string }[];
  risk_score: string[];
  decision_bands: { outcome: string; when: string }[];
}

export async function loadPolicy(env: NodeJS.ProcessEnv = process.env): Promise<PolicyRules> {
  const file = path.join(repoRoot(env), "services/origination-svc/app/rules.py");
  const src = await readFile(file, "utf8"); // throws ENOENT -> surfaced to the client as an error
  const tunables: Record<string, number> = {};
  for (const m of src.matchAll(/^([A-Z][A-Z_]+)\s*=\s*([0-9][0-9_.]*)\b/gm)) {
    tunables[m[1]] = Number(m[2].replaceAll("_", ""));
  }
  const codes = [...new Set([...src.matchAll(/"(POL-\d{2}_[A-Z_]+)"/g)].map((m) => m[1]))];
  const t = tunables;
  const ruleText: Record<string, string> = {
    "POL-01": `age >= ${t.MIN_AGE}`,
    "POL-02": `credit_score >= ${t.MIN_CREDIT_SCORE}`,
    "POL-03": `${t.MIN_AMOUNT} <= amount <= ${t.MAX_AMOUNT}`,
    "POL-04": `${t.MIN_TERM_MONTHS} <= term_months <= ${t.MAX_TERM_MONTHS}`,
    "POL-05": `(monthly_debt + new EMI at ${t.ANNUAL_RATE * 100}% APR) / monthly income <= ${t.MAX_DTI}`,
  };
  return {
    source: "services/origination-svc/app/rules.py",
    tunables,
    policy_gates: codes.map((code) => ({ code, rule: ruleText[code.slice(0, 6)] ?? "see rules.py" })),
    risk_score: [
      "0-100, higher = riskier; additive points:",
      "credit score >=750: 5 | 700-749: 15 | 650-699: 30 | <650: 45",
      "DTI > 40%: +25 | DTI 30-40%: +15",
      "SELF_EMPLOYED: +10 | UNEMPLOYED: +30",
      "amount > 3x annual income: +10",
    ],
    decision_bands: [
      { outcome: "DECLINED", when: "any policy gate fails (risk_score is null)" },
      { outcome: "APPROVED", when: `risk_score <= ${t.APPROVE_MAX_SCORE}` },
      { outcome: "REFERRED", when: `${t.APPROVE_MAX_SCORE} < risk_score <= ${t.REFER_MAX_SCORE}` },
      { outcome: "DECLINED", when: `risk_score > ${t.REFER_MAX_SCORE}` },
    ],
  };
}

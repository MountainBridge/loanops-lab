#!/usr/bin/env python3
"""Score the regression orchestrator on evals/cases/*.json (30 known rule changes).

  python3 evals/run_evals.py                 # dry-run on the synthetic fixtures (no key) -> evals/report.md
  python3 evals/run_evals.py --live          # real Claude (ANTHROPIC_API_KEY); --cases E01,P28 to limit cost
  make eval                                  # same as the first line

Metrics per case, then micro-averaged:
  story recall      expected stories the context-reader named / expected stories
  scenario recall   expected probes some generated scenario asserts / expected probes
                    (a probe = inputs + expected result, e.g. credit_score 599 -> DECLINED; matched on the
                    EFFECTIVE input, persona + overrides, so a different but equivalent persona still counts)
  schema valid      scenario-writer output passed the full schema + repo checks (first try / after one retry)
  gen pass rate     generated tests passing against the PATCHED code (a failing generated test means the
                    scenario expected the wrong thing: the policy says X, the scenario says Y)

Exit code 1 if any aggregate falls below evals/thresholds.json or a case errors unexpectedly.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORCH = ROOT / "agents/regression-orchestrator"
sys.path.insert(0, str(ORCH))

from orchestrator.backends import BackendError, ClaudeBackend, FakeBackend  # noqa: E402
from orchestrator.pipeline import PipelineError, load_personas, run_pipeline  # noqa: E402

CASES = ROOT / "evals/cases"


def flatten(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def decision_view(s: dict, personas: dict) -> dict:
    p = personas.get(s.get("persona"), {"applicant": {}, "loan": {}})
    eff = {"applicant": {**p["applicant"], **s["overrides"]["applicant"]}, "loan": {**p["loan"], **s["overrides"]["loan"]}}
    return {**flatten(eff, "input."), "expect.outcome": s["expect"]["outcome"]}


def step_view(st: dict) -> dict:
    v = {k: st[k] for k in ("op", "loan_id", "amount_minor", "reference") if k in st}
    if st["op"] == "post":
        v["expect"] = st["expect"]
    else:
        v["expect.status"] = st["expect"]["status"]
        for k in ("matched", "missing_in_ledger", "missing_in_statement", "amount_mismatches"):
            v[f"expect.{k}#"] = len(st["expect"].get(k, []))
    return v


def probe_hit(probe: dict, scenarios: list[dict], personas: dict) -> bool:
    if probe["target"] == "decision":
        views = [decision_view(s, personas) for s in scenarios if s.get("target", "decision") == "decision"]
        return any(all(v.get(k) == val for k, val in probe["where"].items()) for v in views)
    steps = [step_view(st) for s in scenarios if s.get("target") == "ledger" for st in s["steps"]]
    return any(all(v.get(k) == val for k, val in probe["step"].items()) for v in steps)


def run_case(case: dict, out: Path, live: bool, personas: dict) -> dict:
    exp = case["expected"]
    row = {"id": case["id"], "category": case["category"], "flaw": case.get("fixture_flaw"),
           "stories_expected": len(exp["stories"]), "probes_expected": len(exp["probes"])}
    if live:
        backend = ClaudeBackend(ROOT, total_budget_usd=1.0)
    else:
        dr = {k: v for k, v in case["dry_run"].items() if not k.startswith("_")}
        backend = FakeBackend(responses=dr)
    try:
        r = run_pipeline(ROOT, case["diff"], backend, out, case["id"])
    except (PipelineError, BackendError) as e:
        msg = str(e)
        expected_err = exp.get("pipeline_error")
        ctx_file = out / case["id"] / "context.json"  # steps before the failure still left evidence
        named = set(json.loads(ctx_file.read_text())["affected_stories"]) if ctx_file.exists() else set()
        row.update(error=msg[:300], error_expected=bool(expected_err and expected_err in msg),
                   stories_hit=len(set(exp["stories"]) & named),
                   probes_hit=0, missed=[p["name"] for p in exp["probes"]], schema_first=False, schema_final=False, gen_total=0, gen_passed=0,
                   existing_failed=None, recommendation="ERROR", tokens=None)
        return row
    sw = r.attempts.get("scenario-writer", [])
    named = set(r.context.get("affected_stories", []))
    row.update(
        error=None, error_expected=False,
        stories_hit=len(set(exp["stories"]) & named),
        probes_hit=sum(probe_hit(p, r.scenarios["scenarios"], personas) for p in exp["probes"]),
        missed=[p["name"] for p in exp["probes"] if not probe_hit(p, r.scenarios["scenarios"], personas)],
        schema_first=bool(sw and sw[0]["valid"]), schema_final=bool(sw and sw[-1]["valid"]),
        gen_total=r.generated_passed + r.generated_failed, gen_passed=r.generated_passed,
        existing_failed=r.existing_failed, recommendation=r.recommendation,
        tokens={"source": r.tokens["source"], **r.tokens["totals"]},
    )
    return row


def aggregate(rows: list[dict]) -> dict:
    def ratio(a, b):
        return round(a / b, 3) if b else 0.0
    n = len(rows)
    return {
        "cases": n,
        "story_recall": ratio(sum(r["stories_hit"] for r in rows), sum(r["stories_expected"] for r in rows)),
        "scenario_recall": ratio(sum(r["probes_hit"] for r in rows), sum(r["probes_expected"] for r in rows)),
        "schema_valid_first_try": ratio(sum(r["schema_first"] for r in rows), n),
        "schema_valid": ratio(sum(r["schema_final"] for r in rows), n),
        "generated_pass_rate": ratio(sum(r["gen_passed"] for r in rows), sum(r["gen_total"] for r in rows)),
        "errors_expected": sum(1 for r in rows if r["error"] and r["error_expected"]),
        "errors_unexpected": sum(1 for r in rows if r["error"] and not r["error_expected"]),
    }


def table(rows: list[dict]) -> list[str]:
    out = ["| case | category | stories | scenarios | schema 1st/final | generated pass | existing fails | rec | fixture flaw |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(
            f"| {r['id']} | {r['category']} | {r['stories_hit']}/{r['stories_expected']} | "
            f"{r['probes_hit']}/{r['probes_expected']} | {'✓' if r['schema_first'] else '✗'}/{'✓' if r['schema_final'] else '✗'} | "
            f"{r['gen_passed']}/{r['gen_total']} | {'—' if r['existing_failed'] is None else r['existing_failed']} | "
            f"{r['recommendation']} | {r['flaw'] or ''}{' — ERROR (expected)' if r['error'] and r['error_expected'] else ''}"
            f"{' — ERROR: ' + r['error'] if r['error'] and not r['error_expected'] else ''} |")
    return out


def guardrail_violations(rows: list[dict]) -> list[str]:
    return [r["id"] for r in rows if r["recommendation"] == "MERGE" and (r["existing_failed"] or r["gen_total"] - r["gen_passed"])]


def report_md(rows: list[dict], agg: dict, thresholds: dict, live: bool, failed: list[str]) -> str:
    mode = "live (Claude)" if live else "dry-run (synthetic fixtures)"
    lines = [
        "# Eval report — regression orchestrator",
        "",
        f"Mode: **{mode}** · {agg['cases']} cases from `evals/cases/` · generated by `make eval` "
        f"(`python3 evals/run_evals.py{' --live' if live else ''}`).",
        "",
    ]
    if not live:
        lines += [
            "> **Read this first.** In dry-run the subagent replies are synthetic fixtures built by "
            "`evals/make_cases.py`, not Claude. A few are deliberately flawed (see the last column) so the grader "
            "has real misses to catch. These numbers therefore test the **pipeline and the grader**: the diffs are "
            "real and are applied and tested for real, but the scenarios are not model output. "
            "Run `python3 evals/run_evals.py --live` with an API key to score Claude.",
            "",
        ]
    lines += [
        "## Summary",
        "",
        "| metric | value | threshold |",
        "|---|---|---|",
        *[f"| {k} | {agg[k]} | {('≥ ' + str(thresholds[k])) if k in thresholds else ''} |"
          for k in ("story_recall", "scenario_recall", "schema_valid_first_try", "schema_valid", "generated_pass_rate")],
        f"| errors (expected / unexpected) | {agg['errors_expected']} / {agg['errors_unexpected']} | 0 unexpected |",
        "",
        f"**Result: {'PASS' if not failed else 'FAIL — ' + '; '.join(failed)}**",
        "",
        "## Per case",
        "",
        *table(rows),
        "",
        "## Misses",
        "",
        *([f"- {r['id']}: missed scenario(s): {', '.join(r['missed'])}" for r in rows if r.get("missed")]
          or ["- none"]),
        "",
        "How to read it: *stories* = expected story IDs the context-reader named; *scenarios* = expected behaviours "
        "(probes) some generated scenario asserts; *schema* = scenario-writer output valid on the first try / after "
        "one corrective retry; *generated pass* = generated tests passing against the patched code; *existing "
        "fails* = old tests that encode the old rule (expected for most rule changes); *rec* = final recommendation. "
        "In dry-run every evidence-packer fixture says MERGE, so HOLD here is the code guardrail at work. A rule "
        "change with 0 existing fails means no old test pinned that boundary: a coverage gap worth a look.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="call Claude instead of the fixtures (needs ANTHROPIC_API_KEY)")
    ap.add_argument("--cases", help="comma-separated id prefixes, e.g. E01,P28")
    ap.add_argument("--out", default=str(ROOT / "evidence/evals"), help="evidence root for the runs")
    ap.add_argument("--report", default=str(ROOT / "evals/report.md"))
    ap.add_argument("-j", "--jobs", type=int, default=4)
    args = ap.parse_args(argv)

    cases = [json.loads(p.read_text()) for p in sorted(CASES.glob("*.json"))]
    if args.cases:
        wanted = tuple(args.cases.split(","))
        cases = [c for c in cases if c["id"].startswith(wanted)]
    if not cases:
        print("no eval cases found", file=sys.stderr)
        return 2
    personas = load_personas(ROOT)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=1 if args.live else args.jobs) as pool:
        rows = list(pool.map(lambda c: run_case(c, out, args.live, personas), cases))

    agg = aggregate(rows)
    thresholds = json.loads((ROOT / "evals/thresholds.json").read_text())
    failed = [f"{k} {agg[k]} < {v}" for k, v in thresholds.items() if not k.startswith("_") and agg[k] < v]
    if agg["errors_unexpected"]:
        failed.append(f"{agg['errors_unexpected']} unexpected error(s)")
    if guardrail_violations(rows):
        failed.append(f"MERGE despite failing tests: {', '.join(guardrail_violations(rows))}")

    print("\n".join(table(rows)))
    print()
    for k in ("story_recall", "scenario_recall", "schema_valid_first_try", "schema_valid", "generated_pass_rate"):
        print(f"{k:24} {agg[k]:.3f}" + (f"   (threshold {thresholds[k]})" if k in thresholds else ""))
    print(f"{'errors':24} {agg['errors_expected']} expected, {agg['errors_unexpected']} unexpected")
    print(f"\nEVAL {'PASS' if not failed else 'FAIL: ' + '; '.join(failed)}")

    Path(args.report).write_text(report_md(rows, agg, thresholds, args.live, failed))
    (out / "report.json").write_text(json.dumps({"aggregate": agg, "cases": rows}, indent=2) + "\n")
    print(f"report: {Path(args.report).relative_to(ROOT) if Path(args.report).is_relative_to(ROOT) else args.report}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

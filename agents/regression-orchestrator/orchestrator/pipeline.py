"""The working path: PR diff -> context -> scenarios -> tests -> run -> evidence pack -> PR proposal.

The step ORDER is fixed in code (a workflow), and each judgement call inside a step is a subagent. That
split is deliberate: you get predictable control flow and cost, while the model does what only a model can
(read a diff, imagine boundary cases, write a summary). Guardrails are enforced in code, not in prompts:

  * the model's view of the diff is trimmed to a token budget, and every cut is logged (budget.json)
  * every subagent output is JSON-schema validated; invalid output gets ONE retry with the exact errors
  * story IDs and persona names must exist in the repo (anti-hallucination check)
  * the change is applied to a scratch copy; the real working tree is never modified
  * MERGE is impossible if any test failed, whatever the evidence-packer says
  * the PR proposal is only written to evidence/; it is a draft unless the recommendation is MERGE
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator

from . import agents
from .backends import USAGE_KEYS, Backend, BackendError
from .budget import DEFAULT_DIFF_BUDGET, trim_diff
from .prompts import app_context, scenario_handoff
from .render import (decision_scenarios, junit_class_name, ledger_scenarios, render_junit, render_karate,
                     render_pytest)
from .runners import RunnerError, parse_junit_xml, run_junit, run_pytest

SCHEMAS = Path(__file__).parent / "schemas"
MAX_ATTEMPTS = 2
JUNIT_PKG = "services/payments-svc/src/test/java/lab/loanops/payments"

# Price multipliers on the base input price (prompt-caching docs, Sonnet 5.6): 5-minute cache write 1.25x,
# cache read 0.05x. Used only to express "what caching saved" as an input-cost ratio, never as dollars.
CACHE_WRITE_X, CACHE_READ_X = 1.25, 0.05


class PipelineError(RuntimeError):
    pass


@dataclass
class RunResult:
    run_id: str
    evidence_dir: Path
    recommendation: str
    generated_passed: int
    generated_failed: int
    existing_passed: int
    existing_failed: int
    failures: list[str]
    context: dict = field(default_factory=dict)
    scenarios: dict = field(default_factory=dict)
    results: list[dict] = field(default_factory=list)
    attempts: dict = field(default_factory=dict)
    tokens: dict = field(default_factory=dict)
    pr: dict | None = None


def load_schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text())


def known_stories(repo: Path) -> set[str]:
    return set(re.findall(r"^\|\s*(LOAN-\d{3})\s*\|", (repo / "docs/stories.md").read_text(), re.M))


def load_personas(repo: Path) -> dict[str, dict]:
    return {p["persona"]: p for p in json.loads((repo / "data/synthetic/applicants.json").read_text())}


def ask(backend: Backend, spec: agents.SubagentSpec, handoff: str, extra_check=None, prefix: str | None = None,
        attempts: dict | None = None) -> dict:
    """Call a subagent and insist on schema-valid JSON. One corrective retry, then fail loudly."""
    schema = load_schema(spec.schema) if spec.schema else None
    validator = Draft202012Validator(schema) if schema else None
    prompt = handoff
    errors: list[str] = []
    log = (attempts if attempts is not None else {}).setdefault(spec.name, [])
    for _attempt in range(MAX_ATTEMPTS):
        raw = backend.run(spec, prompt, schema, prefix=prefix)
        data, errors = raw, []
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                errors = [f"output is not valid JSON ({e.msg} at char {e.pos}); return the JSON object only"]
        if not errors and validator:
            errors = schema_errors(validator, data)
        if not errors and extra_check:
            errors = extra_check(data)
        log.append({"valid": not errors, "errors": errors[:10]})
        if not errors:
            return data
        prompt = (
            f"{handoff}\n\n<previous_output_errors>\nYour previous output was rejected:\n- "
            + "\n- ".join(errors)
            + "\nReturn a corrected JSON object only.\n</previous_output_errors>"
        )
    raise PipelineError(f"{spec.name} returned invalid output after {MAX_ATTEMPTS} attempts: {errors}")


def schema_errors(validator: Draft202012Validator, data) -> list[str]:
    """Readable, actionable errors. For an anyOf (decision vs ledger scenario) the bare message is useless
    ("not valid under any of the given schemas"), so report the errors of the branch that came closest."""
    def flatten(err) -> list:
        if err.validator == "anyOf" and err.context:
            branches: dict = {}
            for sub in err.context:
                branches.setdefault(sub.schema_path[0], []).append(sub)
            best = min(branches.values(), key=len)
            return [leaf for sub in best for leaf in flatten(sub)]
        return [err]

    out = []
    for err in validator.iter_errors(data):
        for leaf in flatten(err):
            out.append(f"{'/'.join(map(str, leaf.absolute_path)) or '(root)'}: {leaf.message}")
    return list(dict.fromkeys(out))


def touched_services(diff: str) -> set[str]:
    return set(re.findall(r"(?m)^\+\+\+ b/services/([\w-]+)/", diff))


def run_pipeline(repo: Path, diff: str, backend: Backend, out_dir: Path, run_id: str,
                 diff_budget: int = DEFAULT_DIFF_BUDGET, raise_pr: bool = False) -> RunResult:
    stories = known_stories(repo)
    personas = load_personas(repo)
    attempts: dict = {}
    ev = out_dir / run_id
    if ev.exists():
        shutil.rmtree(ev)
    ev.mkdir(parents=True)
    (ev / "change.patch").write_text(diff)

    # 0. context-budget guard: the model sees a trimmed view; the full diff is still applied and tested --
    diff_view, budget = trim_diff(diff, diff_budget)
    _dump(ev / "budget.json", budget.as_dict())

    # 1. context-reader --------------------------------------------------------------------------
    def stories_exist(d: dict) -> list[str]:
        return [f"affected_stories: {s} is not in docs/stories.md" for s in d["affected_stories"] if s not in stories]

    context = ask(backend, agents.CONTEXT_READER, f"<diff>\n{diff_view}\n</diff>", stories_exist, attempts=attempts)
    _dump(ev / "context.json", context)

    # 2. scenario-writer: stable app context in a cached prefix, the rule change in the handoff -----------
    def scenarios_ok(d: dict) -> list[str]:
        errs = []
        for s in d["scenarios"]:
            if s["story_id"] not in stories:
                errs.append(f"{s['id']}: story {s['story_id']} is not in docs/stories.md")
            if s.get("target") == "decision" and s["persona"] not in personas:
                errs.append(f"{s['id']}: persona {s['persona']!r} not in {sorted(personas)}")
            for k in ("title", "why"):  # strict tools accept but do not enforce maxLength: code does
                if len(s[k]) > 300:
                    errs.append(f"{s['id']}: {k} longer than 300 characters")
        ids = [s["id"] for s in d["scenarios"]]
        if len(ids) != len(set(ids)):
            errs.append("scenario ids must be unique")
        return errs

    scenarios = ask(backend, agents.SCENARIO_WRITER, scenario_handoff(context, stories, diff_view), scenarios_ok,
                    prefix=app_context(repo), attempts=attempts)
    _dump(ev / "scenarios.json", scenarios)

    # 3. render: one scenario list -> pytest (decision), JUnit (ledger), Karate Gherkin (both) ----------
    slug = re.sub(r"[^a-z0-9]+", "_", run_id.lower())
    test_name = f"test_agent_{slug}.py"
    junit_cls = junit_class_name(run_id)
    dec, led = decision_scenarios(scenarios), ledger_scenarios(scenarios)
    py_src = render_pytest(scenarios, personas, run_id) if dec else None
    java_src = render_junit(scenarios, run_id) if led else None
    feature = render_karate(scenarios, personas, run_id)
    _check_gherkin(feature)
    if py_src:
        (ev / test_name).write_text(py_src)
    if java_src:
        (ev / f"{junit_cls}.java").write_text(java_src)
    (ev / f"agent_{slug}.feature").write_text(feature)

    # 4. test-runner: apply the PR to a scratch copy, run generated + existing tests -----------------
    work = ev / "workspace"
    ignore = shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc", "target")
    for svc_name in ("origination-svc", "payments-svc"):
        shutil.copytree(repo / "services" / svc_name, work / "services" / svc_name, ignore=ignore)
    shutil.copytree(repo / "data/synthetic", work / "data/synthetic")  # existing tests read the personas
    # GIT_CEILING_DIRECTORIES stops git discovering the enclosing repo; inside a repo, `git apply` resolves
    # paths from the repo root and silently SKIPS files that don't match, which would fake a green run.
    applied = subprocess.run(["git", "apply", "--verbose", "--whitespace=nowarn", str(ev / "change.patch")],
                             cwd=work, capture_output=True, text=True,
                             env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work.parent)})
    if applied.returncode != 0 or "Applied patch" not in applied.stderr:
        raise PipelineError(f"diff did not apply to the services: {(applied.stderr or applied.stdout).strip()}")
    (ev / "apply.log").write_text(applied.stderr)

    touched = touched_services(diff)
    results: list[dict] = []
    try:
        if py_src or "origination-svc" in touched:
            gen_dir = work / "services/origination-svc/tests/generated"
            gen_dir.mkdir()
            if py_src:
                (gen_dir / test_name).write_text(py_src)
            results += run_pytest(work / "services/origination-svc", ev / "junit.xml", ev / "pytest.log")
        if java_src or "payments-svc" in touched:
            if java_src:
                (work / JUNIT_PKG / f"{junit_cls}.java").write_text(java_src)
            results += run_junit(work / "services/payments-svc", junit_cls, ev / "junit-java.log", ev / "surefire")
    except RunnerError as e:
        raise PipelineError(str(e)) from e
    gen = [r for r in results if r["generated"]]
    old = [r for r in results if not r["generated"]]
    failures = [f"{r['classname']}::{r['name']}" for r in results if not r["passed"]]
    _dump(ev / "results.json", results)

    # 5. evidence-packer + code guardrail ---------------------------------------------------------
    narrative = ask(backend, agents.EVIDENCE_PACKER, (
        f"<rule_change>\n{json.dumps(context, indent=2)}\n</rule_change>\n"
        f"<scenarios>\n{json.dumps(scenarios, indent=2)}\n</scenarios>\n"
        f"<results generated_passed='{_n(gen, True)}' generated_failed='{_n(gen, False)}' "
        f"existing_passed='{_n(old, True)}' existing_failed='{_n(old, False)}'>\n"
        + "\n".join(f"FAILED {f}" for f in failures) + "\n</results>"
    ), attempts=attempts)
    recommendation = narrative["recommendation"]
    if failures and recommendation == "MERGE":
        recommendation = "HOLD"
        narrative["risk_notes"].append(f"Guardrail: MERGE overridden to HOLD because {len(failures)} test(s) failed.")
    narrative["recommendation"] = recommendation
    _dump(ev / "evidence.json", narrative)

    result = RunResult(run_id, ev, recommendation, _n(gen, True), _n(gen, False), _n(old, True), _n(old, False),
                       failures, context, scenarios, results, attempts)
    summary = _summary(result, context, scenarios, gen, narrative, budget.as_dict())

    # 6. pr-raiser: a proposal written to evidence/pr/, never sent anywhere ------------------------------
    if raise_pr:
        result.pr = _raise_pr(backend, ev, summary, recommendation, attempts)

    result.tokens = token_report(backend)
    _dump(ev / "tokens.json", result.tokens)
    summary += _tokens_md(result.tokens) + _pr_md(result.pr)
    (ev / "summary.md").write_text(summary)
    shutil.rmtree(work)  # the scratch copy is not evidence; the patch + generated tests are
    return result


def _raise_pr(backend: Backend, ev: Path, summary: str, recommendation: str, attempts: dict) -> dict:
    def safe(d: dict) -> list[str]:
        return [f"branch {d['branch']!r} is protected"] if d["branch"].split("/")[-1] in ("main", "master") else []

    pr = ask(backend, agents.PR_RAISER, f"<evidence_summary>\n{summary}\n</evidence_summary>\n"
             f"<recommendation>{recommendation}</recommendation>", safe, attempts=attempts)
    if recommendation != "MERGE" and not pr["draft"]:
        pr["draft"] = True  # guardrail: only a MERGE recommendation may produce a ready-for-review PR
        pr["body"] += f"\n\n> Guardrail: marked draft because the recommendation is {recommendation}."
    (ev / "pr").mkdir()
    (ev / "pr/branch.txt").write_text(pr["branch"] + "\n")
    (ev / "pr/PR.md").write_text(f"# {pr['title']}\n\n{pr['body']}\n")
    _dump(ev / "pr/pr.json", {**pr, "github_called": False})
    return pr


def token_report(backend: Backend) -> dict:
    rows = [{"agent": c.agent, **{k: c.usage.get(k, 0) for k in USAGE_KEYS}} for c in backend.calls]
    tot = {k: sum(r[k] for r in rows) for k in USAGE_KEYS}
    cached = tot["cache_creation_input_tokens"] + tot["cache_read_input_tokens"]
    all_in = tot["input_tokens"] + cached
    with_cache = tot["input_tokens"] + CACHE_WRITE_X * tot["cache_creation_input_tokens"] + CACHE_READ_X * tot["cache_read_input_tokens"]
    source = getattr(backend, "usage_source", "live")
    notes = {
        "fixture": "Recorded fixture numbers (fixtures/<case>/usage.json), not measured in this run.",
        "estimate": "Estimated from text length (chars/4) with a simulated cache; not measured.",
        "live": "Measured: usage reported by the API for each call.",
    }
    return {
        "source": source, "note": notes.get(source, ""), "calls": rows, "totals": tot,
        "cache_hit_ratio": round(tot["cache_read_input_tokens"] / all_in, 3) if all_in else 0.0,
        "input_cost_units": {"without_cache": all_in, "with_cache": round(with_cache, 1),
                             "multipliers": {"cache_write": CACHE_WRITE_X, "cache_read": CACHE_READ_X}},
    }


def _check_gherkin(feature: str) -> None:
    try:
        from gherkin.parser import Parser
    except ImportError:  # optional dependency; the unit tests require it
        return
    try:
        Parser().parse(feature)
    except Exception as e:
        raise PipelineError(f"rendered Karate feature is not valid Gherkin: {e}") from e


def _parse_junit(path: Path) -> list[dict]:  # kept for callers of the M4 API
    return parse_junit_xml(path, "pytest", "tests.generated.")


def _n(rows: list[dict], passed: bool) -> int:
    return sum(1 for r in rows if r["passed"] is passed)


def _dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _summary(r: RunResult, context: dict, scenarios: dict, gen: list[dict], narrative: dict, budget: dict) -> str:
    by_id = {}
    for row in gen:
        m = re.match(r"(?:test_)?(scn_\d{3})", row["name"])
        if m:
            by_id[m.group(1).upper().replace("_", "-")] = row["passed"]
    trims = budget["actions"]
    lines = [
        f"# Regression evidence — {r.run_id}",
        "",
        f"**Recommendation: {r.recommendation}** — {narrative['headline']}",
        "",
        "## Change",
        *[f"- `{c['name']}`: {c['old']} → {c['new']}" for c in context["rule_changes"]],
        f"- Stories: {', '.join(context['affected_stories'])}",
        f"- Model's view of the diff: {budget['tokens_after']} of {budget['tokens_before']} est. tokens"
        + (f" (budget {budget['budget_tokens']}; " + "; ".join(f"{a['action']} `{a['file']}`: {a['reason']}" for a in trims) + ")"
           if trims else " (within budget, nothing trimmed)"),
        "",
        "## Generated scenarios",
        "| id | target | story | title | expected | result |",
        "|---|---|---|---|---|---|",
        *[f"| {s['id']} | {s.get('target', 'decision')} | {s['story_id']} | {s['title']} | {_expected(s)} | "
          f"{'✅ pass' if by_id.get(s['id']) else '❌ fail'} |" for s in scenarios["scenarios"]],
        "",
        "## Test results (change applied to a scratch copy)",
        f"- generated: {r.generated_passed} passed, {r.generated_failed} failed",
        f"- existing suite: {r.existing_passed} passed, {r.existing_failed} failed",
        *[f"- ❌ `{f}`" for f in r.failures],
        "",
        "## Risk notes",
        *[f"- {n}" for n in narrative["risk_notes"]],
        "",
        "Files: `change.patch`, `budget.json`, `context.json`, `scenarios.json`, generated tests (pytest / JUnit) and "
        "`.feature` (Karate), `junit.xml` / logs, `results.json`, `evidence.json`, `tokens.json`, `pr/`.",
        "",
        "",
    ]
    return "\n".join(lines)


def _expected(s: dict) -> str:
    if s.get("target") == "ledger":
        return " → ".join(st["expect"] if st["op"] == "post" else st["expect"]["status"] for st in s["steps"])
    return s["expect"]["outcome"]


def _tokens_md(t: dict) -> str:
    rows = [f"| {i + 1} | {c['agent']} | {c['input_tokens']} | {c['cache_creation_input_tokens']} | "
            f"{c['cache_read_input_tokens']} | {c['output_tokens']} |" for i, c in enumerate(t["calls"])]
    tot = t["totals"]
    cost = t["input_cost_units"]
    return "\n".join([
        f"## Tokens ({t['source']})",
        f"_{t['note']}_",
        "",
        "| # | agent | input | cache write | cache read | output |",
        "|---|---|---|---|---|---|",
        *rows,
        f"| | **total** | {tot['input_tokens']} | {tot['cache_creation_input_tokens']} | "
        f"{tot['cache_read_input_tokens']} | {tot['output_tokens']} |",
        "",
        f"Cache hit ratio {t['cache_hit_ratio']:.0%}. Input cost in base-price token units: "
        f"{cost['without_cache']} without caching vs {cost['with_cache']} with it.",
        "",
    ]) + "\n"


def _pr_md(pr: dict | None) -> str:
    if not pr:
        return ""
    return (f"## PR proposal (not sent)\n- branch `{pr['branch']}` · {'draft' if pr['draft'] else 'ready'} · "
            f"{pr['title']}\n- files: `pr/branch.txt`, `pr/PR.md`, `pr/pr.json` (GitHub was not called)\n")


__all__ = ["run_pipeline", "PipelineError", "BackendError", "RunResult", "ask", "token_report"]

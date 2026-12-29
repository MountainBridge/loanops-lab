"""The working path for M4: PR diff -> context -> scenarios -> tests -> run -> evidence pack.

The step ORDER is fixed in code (a workflow), and each judgement call inside a step is a subagent. That
split is deliberate: you get predictable control flow and cost, while the model does what only a model can
(read a diff, imagine boundary cases, write a summary). Guardrails are enforced in code, not in prompts:

  * every subagent output is JSON-schema validated; invalid output gets ONE retry with the exact errors
  * story IDs and persona names must exist in the repo (anti-hallucination check)
  * the change is applied to a scratch copy; the real working tree is never modified
  * MERGE is impossible if any test failed, whatever the evidence-packer says
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from jsonschema import Draft202012Validator

from . import agents
from .backends import Backend, BackendError
from .render import render_pytest

SCHEMAS = Path(__file__).parent / "schemas"
MAX_ATTEMPTS = 2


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


def load_schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text())


def known_stories(repo: Path) -> set[str]:
    return set(re.findall(r"^\|\s*(LOAN-\d{3})\s*\|", (repo / "docs/stories.md").read_text(), re.M))


def load_personas(repo: Path) -> dict[str, dict]:
    return {p["persona"]: p for p in json.loads((repo / "data/synthetic/applicants.json").read_text())}


def ask(backend: Backend, spec: agents.SubagentSpec, handoff: str, extra_check=None) -> dict:
    """Call a subagent and insist on schema-valid JSON. One corrective retry, then fail loudly."""
    schema = load_schema(spec.schema) if spec.schema else None
    validator = Draft202012Validator(schema) if schema else None
    prompt = handoff
    errors: list[str] = []
    for _attempt in range(MAX_ATTEMPTS):
        raw = backend.run(spec, prompt, schema)
        data, errors = raw, []
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                errors = [f"output is not valid JSON ({e.msg} at char {e.pos}); return the JSON object only"]
        if not errors and validator:
            errors = [f"{'/'.join(map(str, err.absolute_path)) or '(root)'}: {err.message}"
                      for err in validator.iter_errors(data)]
        if not errors and extra_check:
            errors = extra_check(data)
        if not errors:
            return data
        prompt = (
            f"{handoff}\n\n<previous_output_errors>\nYour previous output was rejected:\n- "
            + "\n- ".join(errors)
            + "\nReturn a corrected JSON object only.\n</previous_output_errors>"
        )
    raise PipelineError(f"{spec.name} returned invalid output after {MAX_ATTEMPTS} attempts: {errors}")


def run_pipeline(repo: Path, diff: str, backend: Backend, out_dir: Path, run_id: str) -> RunResult:
    stories = known_stories(repo)
    personas = load_personas(repo)
    ev = out_dir / run_id
    if ev.exists():
        shutil.rmtree(ev)
    ev.mkdir(parents=True)
    (ev / "change.patch").write_text(diff)

    # 1. context-reader --------------------------------------------------------------------------
    def stories_exist(d: dict) -> list[str]:
        return [f"affected_stories: {s} is not in docs/stories.md" for s in d["affected_stories"] if s not in stories]

    context = ask(backend, agents.CONTEXT_READER, f"<diff>\n{diff}\n</diff>", stories_exist)
    _dump(ev / "context.json", context)

    # 2. scenario-writer: the handoff carries everything it needs (fresh context) ------------------
    def scenarios_ok(d: dict) -> list[str]:
        errs = []
        for s in d["scenarios"]:
            if s["story_id"] not in stories:
                errs.append(f"{s['id']}: story {s['story_id']} is not in docs/stories.md")
            if s["persona"] not in personas:
                errs.append(f"{s['id']}: persona {s['persona']!r} not in {sorted(personas)}")
        ids = [s["id"] for s in d["scenarios"]]
        if len(ids) != len(set(ids)):
            errs.append("scenario ids must be unique")
        return errs

    handoff = (
        f"<rule_change>\n{json.dumps(context, indent=2)}\n</rule_change>\n"
        f"<personas>\n{json.dumps(list(personas.values()), indent=2)}\n</personas>\n"
        f"<known_stories>{', '.join(sorted(stories))}</known_stories>"
    )
    scenarios = ask(backend, agents.SCENARIO_WRITER, handoff, scenarios_ok)
    _dump(ev / "scenarios.json", scenarios)

    # 3. test-writer (deterministic renderer in M4) ------------------------------------------------
    test_src = render_pytest(scenarios, personas, run_id)
    test_name = f"test_agent_{re.sub(r'[^a-z0-9]+', '_', run_id.lower())}.py"
    (ev / test_name).write_text(test_src)

    # 4. test-runner: apply the PR to a scratch copy, run generated + existing tests -----------------
    work = ev / "workspace"
    svc = work / "services/origination-svc"
    shutil.copytree(repo / "services/origination-svc", svc,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
    shutil.copytree(repo / "data/synthetic", work / "data/synthetic")  # existing tests read the personas
    # GIT_CEILING_DIRECTORIES stops git discovering the enclosing repo; inside a repo, `git apply` resolves
    # paths from the repo root and silently SKIPS files that don't match, which would fake a green run.
    applied = subprocess.run(["git", "apply", "--verbose", "--whitespace=nowarn", str(ev / "change.patch")],
                             cwd=work, capture_output=True, text=True,
                             env={**os.environ, "GIT_CEILING_DIRECTORIES": str(work.parent)})
    if applied.returncode != 0 or "Applied patch" not in applied.stderr:
        raise PipelineError(f"diff did not apply to origination-svc: {(applied.stderr or applied.stdout).strip()}")
    (ev / "apply.log").write_text(applied.stderr)
    gen_dir = svc / "tests/generated"
    gen_dir.mkdir()
    (gen_dir / test_name).write_text(test_src)

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={ev / 'junit.xml'}"],
        cwd=svc, capture_output=True, text=True,
    )
    (ev / "pytest.log").write_text(proc.stdout + proc.stderr)
    if not (ev / "junit.xml").exists():
        raise PipelineError(f"pytest produced no report (exit {proc.returncode}):\n{proc.stdout}{proc.stderr}")
    results = _parse_junit(ev / "junit.xml")
    gen = [r for r in results if "tests.generated." in r["classname"]]
    old = [r for r in results if "tests.generated." not in r["classname"]]
    failures = [f"{r['classname']}::{r['name']}" for r in results if not r["passed"]]
    _dump(ev / "results.json", results)

    # 5. evidence-packer + code guardrail ---------------------------------------------------------
    narrative = ask(backend, agents.EVIDENCE_PACKER, (
        f"<rule_change>\n{json.dumps(context, indent=2)}\n</rule_change>\n"
        f"<scenarios>\n{json.dumps(scenarios, indent=2)}\n</scenarios>\n"
        f"<results generated_passed='{_n(gen, True)}' generated_failed='{_n(gen, False)}' "
        f"existing_passed='{_n(old, True)}' existing_failed='{_n(old, False)}'>\n"
        + "\n".join(f"FAILED {f}" for f in failures) + "\n</results>"
    ))
    recommendation = narrative["recommendation"]
    if failures and recommendation == "MERGE":
        recommendation = "HOLD"
        narrative["risk_notes"].append(f"Guardrail: MERGE overridden to HOLD because {len(failures)} test(s) failed.")
    narrative["recommendation"] = recommendation
    _dump(ev / "evidence.json", narrative)

    result = RunResult(run_id, ev, recommendation, _n(gen, True), _n(gen, False), _n(old, True), _n(old, False), failures)
    (ev / "summary.md").write_text(_summary(result, context, scenarios, gen, narrative, backend))
    shutil.rmtree(work)  # the scratch copy is not evidence; the patch + generated test are
    return result


def _parse_junit(path: Path) -> list[dict]:
    out = []
    for tc in ET.parse(path).getroot().iter("testcase"):
        bad = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
        out.append({
            "classname": tc.get("classname", ""), "name": tc.get("name", ""),
            "passed": bad is None and tc.find("skipped") is None,
            "message": (bad.get("message") or "")[:500] if bad is not None else "",
        })
    return out


def _n(rows: list[dict], passed: bool) -> int:
    return sum(1 for r in rows if r["passed"] is passed)


def _dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _summary(r: RunResult, context: dict, scenarios: dict, gen: list[dict], narrative: dict, backend: Backend) -> str:
    by_id = {}
    for row in gen:
        m = re.match(r"test_(scn_\d{3})", row["name"])
        if m:
            by_id[m.group(1).upper().replace("_", "-")] = row["passed"]
    lines = [
        f"# Regression evidence — {r.run_id}",
        "",
        f"**Recommendation: {r.recommendation}** — {narrative['headline']}",
        "",
        "## Change",
        *[f"- `{c['name']}`: {c['old']} → {c['new']}" for c in context["rule_changes"]],
        f"- Stories: {', '.join(context['affected_stories'])}",
        "",
        "## Generated scenarios",
        "| id | story | title | expected | result |",
        "|---|---|---|---|---|",
        *[f"| {s['id']} | {s['story_id']} | {s['title']} | {s['expect']['outcome']} | "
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
        "## Agent trace",
        *[f"- {i + 1}. {c.agent}" + (f" (${c.cost_usd:.4f})" if c.cost_usd else "") for i, c in enumerate(backend.calls)],
        "",
        "Files: `change.patch`, `context.json`, `scenarios.json`, generated test, `junit.xml`, `pytest.log`, "
        "`results.json`, `evidence.json`.",
    ]
    return "\n".join(lines) + "\n"


__all__ = ["run_pipeline", "PipelineError", "BackendError", "RunResult", "ask"]

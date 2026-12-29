"""Dry-run tests: the whole orchestrator pipeline on fixtures, no API key, no network."""

import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from orchestrator import agents
from orchestrator.__main__ import main
from orchestrator.backends import BackendError, ClaudeBackend, FakeBackend
from orchestrator.pipeline import PipelineError, ask, load_schema, run_pipeline

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
CASE = HERE / "fixtures/min-credit-score-600"


@pytest.fixture
def case(tmp_path) -> Path:
    """A writable copy of the fixture case, so tests can tamper with it."""
    dst = tmp_path / "case"
    shutil.copytree(CASE, dst)
    return dst


def run(case_dir: Path, out: Path):
    backend = FakeBackend(case_dir)
    result = run_pipeline(REPO, (case_dir / "change.patch").read_text(), backend, out, "t")
    return result, backend


def test_dry_run_end_to_end(case, tmp_path):
    r, backend = run(case, tmp_path / "ev")

    # Generated scenarios prove the new rule; the stale boundary test in the existing suite is caught.
    assert (r.generated_passed, r.generated_failed) == (4, 0)
    assert r.existing_failed == 1
    assert r.failures == ["tests.test_rules::test_policy_boundaries_are_inclusive"]
    assert r.recommendation == "HOLD"

    for f in ("change.patch", "apply.log", "budget.json", "context.json", "scenarios.json", "junit.xml", "pytest.log",
              "results.json", "evidence.json", "summary.md", "tokens.json", "test_agent_t.py", "agent_t.feature"):
        assert (r.evidence_dir / f).exists(), f
    assert not (r.evidence_dir / "workspace").exists(), "scratch copy must be cleaned up"

    scenarios = json.loads((r.evidence_dir / "scenarios.json").read_text())
    assert not list(Draft202012Validator(load_schema("scenarios.schema.json")).iter_errors(scenarios))
    test_src = (r.evidence_dir / "test_agent_t.py").read_text()
    assert test_src.count("@pytest.mark.story(") == 4 and "@pytest.mark.business" in test_src

    # The real working tree was not touched.
    assert "MIN_CREDIT_SCORE = 580" in (REPO / "services/origination-svc/app/rules.py").read_text()


def test_handoffs_pass_context_explicitly(case, tmp_path):
    _, backend = run(case, tmp_path / "ev")
    order = [c.agent for c in backend.calls]
    assert order == ["context-reader", "scenario-writer", "scenario-writer", "evidence-packer", "pr-raiser"]
    assert "MIN_CREDIT_SCORE = 600" in backend.calls[0].handoff  # the diff itself
    assert '"MIN_CREDIT_SCORE"' in backend.calls[1].handoff  # context-reader's JSON, not "see above"
    # M5: personas, policy and schema moved into the stable (cacheable) prefix; the handoff is per-run only
    assert "clean-salaried" in backend.calls[1].prefix and "clean-salaried" not in backend.calls[1].handoff
    assert backend.calls[1].prefix == backend.calls[2].prefix  # identical prefix => the retry reads the cache


def test_invalid_output_gets_one_corrective_retry(case, tmp_path):
    _, backend = run(case, tmp_path / "ev")
    retry = backend.calls[2].handoff
    assert "<previous_output_errors>" in retry and "not valid JSON" in retry


def test_retry_exhaustion_fails_loudly(case, tmp_path):
    (case / "scenario-writer.json").write_text(json.dumps(["not json", {"scenarios": []}]))
    with pytest.raises(PipelineError, match="scenario-writer returned invalid output after 2 attempts"):
        run(case, tmp_path / "ev")


def test_hallucinated_story_is_rejected(case):
    bad = json.loads((case / "context-reader.json").read_text())
    bad["affected_stories"] = ["LOAN-999"]
    (case / "context-reader.json").write_text(json.dumps([bad, bad]))
    with pytest.raises(PipelineError, match="LOAN-999 is not in docs/stories.md"):
        ask(FakeBackend(case), agents.CONTEXT_READER, "<diff/>",
            lambda d: [f"{s} is not in docs/stories.md" for s in d["affected_stories"] if s == "LOAN-999"])


def test_schema_rejects_extra_fields_and_bad_ids():
    from orchestrator.pipeline import schema_errors

    v = Draft202012Validator(load_schema("scenarios.schema.json"))
    good = json.loads((CASE / "scenario-writer.json").read_text())[1]
    assert not list(v.iter_errors(good))
    bad = json.loads(json.dumps(good))
    bad["scenarios"][0]["story_id"] = "STORY-1"
    bad["scenarios"][0]["expect"]["confidence"] = "high"
    msgs = " ".join(schema_errors(v, bad))  # anyOf errors are unpacked to the closest branch's real errors
    assert "scenarios/0/story_id: 'STORY-1' does not match" in msgs and "Additional properties" in msgs
    assert "not valid under any of the given schemas" not in msgs


def test_guardrail_overrides_merge_when_tests_fail(case, tmp_path):
    ev = json.loads((case / "evidence-packer.json").read_text())
    ev["recommendation"] = "MERGE"
    (case / "evidence-packer.json").write_text(json.dumps(ev))
    r, _ = run(case, tmp_path / "ev")
    assert r.recommendation == "HOLD"
    assert "Guardrail" in (r.evidence_dir / "summary.md").read_text()


def test_diff_that_does_not_apply_is_an_error(case, tmp_path):
    (case / "change.patch").write_text((case / "change.patch").read_text().replace("MIN_AGE = 18", "MIN_AGE = 21"))
    with pytest.raises(PipelineError, match="did not apply"):
        run(case, tmp_path / "ev")


def test_live_backend_requires_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(BackendError, match="ANTHROPIC_API_KEY"):
        ClaudeBackend(REPO)


def test_subagents_are_least_privilege_and_cannot_delegate():
    defs = agents.agent_definitions()
    assert set(defs) == {"context-reader", "scenario-writer", "test-writer", "test-runner", "evidence-packer", "pr-raiser"}
    for name, d in defs.items():
        assert not {"Agent", "Task"} & set(d.tools or []), f"{name} could spawn subagents"
    assert set(defs["context-reader"].tools) == {"Read", "Grep", "Glob"}  # read-only
    assert defs["scenario-writer"].tools == []  # M5: context comes in the cached prefix, output via a strict tool
    assert defs["evidence-packer"].tools == [] and defs["pr-raiser"].tools == []  # pr-raiser cannot reach GitHub


def test_cli_dry_run_exit_code(tmp_path, capsys):
    assert main(["--dry-run", "--out", str(tmp_path)]) == 1  # HOLD
    assert "HOLD: generated 4 passed / 0 failed" in capsys.readouterr().out


def test_agentic_variant_registers_subagents_without_calling_claude():
    from orchestrator.backends import agentic_options

    opts = agentic_options(REPO)
    assert set(opts.agents) >= {"context-reader", "scenario-writer", "evidence-packer"}
    assert opts.max_budget_usd == 2.0 and opts.max_turns == 20

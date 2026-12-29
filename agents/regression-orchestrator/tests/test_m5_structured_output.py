"""M5: strict structured output, Gherkin/JUnit rendering, prompt caching, token accounting, context budget.

Live mode is tested WITHOUT a key or network: a fake Anthropic client records the request body and returns a
response shaped like the real API's, so we can assert exactly what would be sent.
"""

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from gherkin.parser import Parser
from jsonschema import Draft202012Validator

from orchestrator import agents
from orchestrator.backends import BackendError, ClaudeBackend, FakeBackend
from orchestrator.budget import estimate_tokens, trim_diff
from orchestrator.pipeline import PipelineError, ask, load_personas, load_schema, run_pipeline, token_report
from orchestrator.prompts import FEW_SHOT, INSTRUCTIONS, SCENARIO_TOOL, app_context
from orchestrator.render import render_junit, render_karate
from orchestrator.strict import strict_tool_schema, unsupported_keywords

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
FIX = HERE / "fixtures"
SCENARIOS = json.loads((FIX / "min-credit-score-600/scenario-writer.json").read_text())[1]
LEDGER = json.loads((FIX / "recon-tolerance-100/scenario-writer.json").read_text())


# ---------------------------------------------------------------------------------------- strict schema
def test_strict_copy_has_no_keywords_the_api_rejects_but_keeps_them_as_hints():
    full = load_schema("scenarios.schema.json")
    assert unsupported_keywords(full), "sanity: the full schema does use range constraints"
    relaxed = strict_tool_schema(full)
    assert unsupported_keywords(relaxed) == []
    text = json.dumps(relaxed)
    assert "[constraints: minimum=300, maximum=900]" in text  # credit_score ranges survive as description
    assert "$schema" not in relaxed and "$id" not in relaxed
    assert json.dumps(full).count('"additionalProperties": false') == text.count('"additionalProperties": false')


def test_full_schema_still_catches_what_strict_mode_cannot():
    """The API enforces shape; code enforces ranges. A credit score of 950 passes the relaxed schema only."""
    bad = json.loads(json.dumps(SCENARIOS))
    bad["scenarios"][0]["overrides"]["applicant"]["credit_score"] = 950
    assert not list(Draft202012Validator(strict_tool_schema(load_schema("scenarios.schema.json"))).iter_errors(bad))
    assert list(Draft202012Validator(load_schema("scenarios.schema.json")).iter_errors(bad))


def test_few_shot_examples_obey_the_schema_and_are_in_the_prompt():
    v = Draft202012Validator(load_schema("scenarios.schema.json"))
    for ex in FEW_SHOT:
        assert not list(v.iter_errors(ex["output"])), ex["situation"]
    for tag in ("<output_contract>", "<examples>", "<method>", SCENARIO_TOOL):
        assert tag in INSTRUCTIONS
    # Few-shot uses a DIFFERENT rule than the fixture case, so it teaches the format without leaking answers.
    assert "MIN_CREDIT_SCORE" not in INSTRUCTIONS


def test_app_context_is_stable_and_complete():
    a, b = app_context(REPO), app_context(REPO)
    assert a == b  # byte-identical across calls, or the cache never hits
    for needle in ("MIN_CREDIT_SCORE", "class Ledger", "scenarios.schema.json", "LOAN-203", "clean-salaried"):
        assert needle in a
    assert estimate_tokens(INSTRUCTIONS + a) > 512  # above the minimum cacheable length for Sonnet 5.6


# ---------------------------------------------------------------------------------------- live request shape
class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def create(self, **body):
        self.requests.append(body)
        return self.responses.pop(0)

    def count_tokens(self, **body):
        return SimpleNamespace(input_tokens=4321)


def _resp(input_obj=None, text=None, stop="tool_use", usage=(500, 6000, 0, 900)):
    content = [SimpleNamespace(type="tool_use", name=SCENARIO_TOOL, input=input_obj)] if input_obj is not None \
        else [SimpleNamespace(type="text", text=text or "")]
    u = dict(zip(("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"), usage))
    return SimpleNamespace(content=content, stop_reason=stop, usage=SimpleNamespace(**u))


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")

    def make(*responses):
        fm = FakeMessages(responses)
        return ClaudeBackend(REPO, client=SimpleNamespace(messages=fm)), fm
    return make


def test_live_scenario_writer_forces_a_strict_tool_and_caches_the_prefix(live):
    backend, fm = live(_resp(SCENARIOS))
    prefix = app_context(REPO)
    out = ask(backend, agents.SCENARIO_WRITER, "<rule_change/>", prefix=prefix)
    assert out == SCENARIOS
    body = fm.requests[0]
    assert body["model"] == "claude-sonnet-5-6"
    assert body["tool_choice"] == {"type": "tool", "name": SCENARIO_TOOL}
    (tool,) = body["tools"]
    assert tool["strict"] is True and unsupported_keywords(tool["input_schema"]) == []
    # cache breakpoint on the LAST system block: tools + instructions + app context are the cached prefix
    assert body["system"][0]["text"] == INSTRUCTIONS and "cache_control" not in body["system"][0]
    assert body["system"][1] == {"type": "text", "text": prefix, "cache_control": {"type": "ephemeral"}}
    # the per-run handoff is AFTER the breakpoint
    assert body["messages"] == [{"role": "user", "content": "<rule_change/>"}]
    assert backend.calls[0].usage == {"input_tokens": 500, "cache_creation_input_tokens": 6000,
                                      "cache_read_input_tokens": 0, "output_tokens": 900}


def test_live_retry_reuses_the_cache_and_tokens_are_reported(live):
    bad = json.loads(json.dumps(SCENARIOS))
    bad["scenarios"][0]["persona"] = "nobody"
    backend, fm = live(_resp(bad), _resp(SCENARIOS, usage=(560, 0, 6000, 950)))
    from orchestrator.pipeline import load_personas

    personas = load_personas(REPO)
    check = lambda d: [f"{s['id']}: persona" for s in d["scenarios"] if s.get("persona") and s["persona"] not in personas]
    ask(backend, agents.SCENARIO_WRITER, "<rule_change/>", check, prefix=app_context(REPO))
    assert fm.requests[0]["system"] == fm.requests[1]["system"]  # same prefix -> cache read on the retry
    assert "<previous_output_errors>" in fm.requests[1]["messages"][0]["content"]
    t = token_report(backend)
    assert t["source"] == "live"
    assert t["totals"]["cache_read_input_tokens"] == 6000 and t["cache_hit_ratio"] > 0.4
    assert t["input_cost_units"]["with_cache"] < t["input_cost_units"]["without_cache"]


def test_live_missing_tool_call_is_retried_and_schema_enforcement_failure_raises(live):
    backend, _ = live(_resp(text="I think the scenarios are...", stop="max_tokens"), _resp(SCENARIOS))
    assert ask(backend, agents.SCENARIO_WRITER, "<x/>", prefix="ctx") == SCENARIOS
    backend, _ = live(_resp(text="", stop="schema_enforcement_failed"))
    with pytest.raises(BackendError, match="schema_enforcement_failed"):
        ask(backend, agents.SCENARIO_WRITER, "<x/>", prefix="ctx")


def test_live_token_budget_is_a_hard_stop(live):
    backend, _ = live(_resp(SCENARIOS, usage=(100, 0, 0, 100)))
    backend.token_budget = 150
    ask(backend, agents.SCENARIO_WRITER, "<x/>", prefix="ctx")
    with pytest.raises(BackendError, match="token budget 150 exhausted"):
        ask(backend, agents.SCENARIO_WRITER, "<x/>", prefix="ctx")


def test_live_count_tokens_uses_the_same_request(live):
    backend, _ = live()
    n = backend.count_tokens(agents.SCENARIO_WRITER, "<x/>", load_schema("scenarios.schema.json"), "ctx")
    assert n == 4321


def test_agent_sessions_turn_on_the_write_guard(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    opts = ClaudeBackend(REPO).agent_options(agents.CONTEXT_READER, None, None)
    assert opts.env == {"LOANOPS_AGENT": "1"} and opts.setting_sources == ["project"]


# ---------------------------------------------------------------------------------------- rendering
def test_karate_feature_is_valid_gherkin_with_story_and_kind_tags():
    personas = load_personas(REPO)
    for scen in (SCENARIOS, LEDGER):
        doc = Parser().parse(render_karate(scen, personas, "t"))
        children = [c["scenario"] for c in doc["feature"]["children"] if "scenario" in c]
        assert len(children) == len(scen["scenarios"])
        for child, s in zip(children, scen["scenarios"]):
            tags = {t["name"] for t in child["tags"]}
            assert {f"@{s['story_id']}", f"@{s['kind']}", "@generated"} <= tags
            assert child["name"].startswith(s["id"])


def test_karate_decision_scenario_sets_only_the_overrides():
    feature = render_karate(SCENARIOS, load_personas(REPO), "t")
    first = feature.split("Scenario: SCN-002")[0]
    assert "* set body.applicant.credit_score = 599" in first
    assert "match response.decision.policy_failures contains 'POL-02_MIN_CREDIT_SCORE'" in first
    assert "match response.decision.risk_score == null" in first


def test_karate_ledger_scenarios_isolate_ids_on_a_shared_server():
    feature = render_karate(LEDGER, {}, "t")
    assert "* def ref1 = run + '-' + \"UTR-1\"" in feature
    assert "And match response.status == 'MATCHED'" not in feature  # can't hold on a shared ledger
    assert "And match response.amountMismatches[*].reference contains ref1" in feature


def test_junit_render_has_story_annotations_and_minor_unit_longs():
    src = render_junit(LEDGER, "t")
    assert src.count("@Story(value = \"LOAN-203\", kind = \"business\")") == 4
    assert "l.postPayment(\"APP-1\", 10000L, \"UTR-1\")" in src
    assert not re.search(r"\b(double|float)\s+\w", src)  # never floating point for money


def test_ledger_case_end_to_end_runs_generated_junit(tmp_path):
    case = FIX / "recon-tolerance-100"
    r = run_pipeline(REPO, (case / "change.patch").read_text(), FakeBackend(case), tmp_path, "t")
    assert (r.generated_passed, r.generated_failed) == (5, 0)
    assert r.failures == ["lab.loanops.payments.LedgerTest::reconciliationReportsEveryBreakType"]
    assert r.recommendation == "HOLD"
    assert (r.evidence_dir / "AgentGeneratedTTest.java").exists() and (r.evidence_dir / "agent_t.feature").exists()
    assert not (r.evidence_dir / "test_agent_t.py").exists()  # no decision scenarios -> no pytest file
    assert "Ledger.java" in (REPO / "services/payments-svc/src/main/java/lab/loanops/payments/Ledger.java").name
    assert "RECON_TOLERANCE_MINOR" not in (REPO / "services/payments-svc/src/main/java/lab/loanops/payments/Ledger.java").read_text()


# ---------------------------------------------------------------------------------------- tokens + budget
def test_dry_run_tokens_are_labelled_fixture(tmp_path):
    case = FIX / "min-credit-score-600"
    r = run_pipeline(REPO, (case / "change.patch").read_text(), FakeBackend(case), tmp_path, "t")
    t = json.loads((r.evidence_dir / "tokens.json").read_text())
    assert t["source"] == "fixture" and "not measured" in t["note"]
    writes = [c for c in t["calls"] if c["agent"] == "scenario-writer"]
    assert writes[0]["cache_creation_input_tokens"] > 0 and writes[1]["cache_read_input_tokens"] > 0
    assert "## Tokens (fixture)" in (r.evidence_dir / "summary.md").read_text()


def test_without_usage_fixture_tokens_are_estimated_and_cache_is_simulated(tmp_path):
    case = tmp_path / "case"
    shutil.copytree(FIX / "min-credit-score-600", case)
    (case / "usage.json").unlink()
    backend = FakeBackend(case)
    run_pipeline(REPO, (case / "change.patch").read_text(), backend, tmp_path / "ev", "t")
    t = token_report(backend)
    assert t["source"] == "estimate"
    sw = [c for c in t["calls"] if c["agent"] == "scenario-writer"]
    assert sw[0]["cache_creation_input_tokens"] == sw[1]["cache_read_input_tokens"] > 0


def _big_diff() -> str:
    rules = (FIX / "min-credit-score-600/change.patch").read_text()
    lock = "diff --git a/loan-ui/package-lock.json b/loan-ui/package-lock.json\n--- a/loan-ui/package-lock.json\n" \
           "+++ b/loan-ui/package-lock.json\n@@ -1,1 +1,4000 @@\n" + "".join(f'+    "pkg-{i}": "1.0.{i}",\n' for i in range(4000))
    docs = "diff --git a/docs/LEARN.md b/docs/LEARN.md\n--- a/docs/LEARN.md\n+++ b/docs/LEARN.md\n@@ -1,1 +1,2 @@\n+note\n"
    return lock + rules + docs


def test_budget_guard_keeps_the_rule_change_and_logs_what_it_cut():
    view, rep = trim_diff(_big_diff(), budget_tokens=2000)
    assert rep.tokens_before > 2000 >= rep.tokens_after
    assert "+MIN_CREDIT_SCORE = 600" in view and "docs/LEARN.md" in view
    assert "pkg-10" not in view
    (cut,) = rep.actions
    assert cut["action"] == "dropped" and cut["file"] == "loan-ui/package-lock.json" and "lockfile" in cut["reason"]
    assert "[budget-guard]" in view


def test_budget_guard_is_a_no_op_within_budget():
    d = (FIX / "min-credit-score-600/change.patch").read_text()
    view, rep = trim_diff(d)
    assert view == d and rep.actions == []


def test_pipeline_trims_the_models_view_but_tests_the_full_diff(tmp_path):
    case = FIX / "min-credit-score-600"
    backend = FakeBackend(case)
    r = run_pipeline(REPO, (case / "change.patch").read_text(), backend, tmp_path, "t", diff_budget=10)
    b = json.loads((r.evidence_dir / "budget.json").read_text())
    assert b["budget_tokens"] == 10 and b["actions"], "a tiny budget must log a cut"
    assert "+MIN_CREDIT_SCORE = 600" not in backend.calls[0].handoff  # the model saw the trimmed view...
    assert r.generated_passed == 4  # ...but the FULL diff was applied and tested


def test_rendered_feature_that_is_not_gherkin_fails_loudly(monkeypatch, tmp_path):
    import orchestrator.pipeline as pl

    monkeypatch.setattr(pl, "render_karate", lambda *a: "Scenario without a feature\n  Given oops")
    case = FIX / "min-credit-score-600"
    with pytest.raises(PipelineError, match="not valid Gherkin"):
        run_pipeline(REPO, (case / "change.patch").read_text(), FakeBackend(case), tmp_path, "t")


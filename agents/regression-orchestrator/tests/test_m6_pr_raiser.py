"""M6: pr-raiser writes a PR proposal to the evidence pack; code keeps it a draft and off main; GitHub is never called."""

import json
import shutil
from pathlib import Path

import pytest

from orchestrator import agents
from orchestrator.backends import FakeBackend
from orchestrator.pipeline import PipelineError, run_pipeline

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
FIX = HERE / "fixtures"


# ---------------------------------------------------------------------------------------- M6: pr-raiser
def test_pr_raiser_writes_a_proposal_and_never_calls_github(tmp_path):
    case = FIX / "min-credit-score-600"
    r = run_pipeline(REPO, (case / "change.patch").read_text(), FakeBackend(case), tmp_path, "t")
    pr_dir = r.evidence_dir / "pr"
    assert (pr_dir / "branch.txt").read_text().strip() == "regression/min-credit-score-600"
    meta = json.loads((pr_dir / "pr.json").read_text())
    assert meta["github_called"] is False
    # the fixture asked for a ready PR, but the recommendation is HOLD: code forces a draft
    assert meta["draft"] is True and "Guardrail: marked draft" in (pr_dir / "PR.md").read_text()
    assert "## PR proposal (not sent)" in (r.evidence_dir / "summary.md").read_text()
    assert agents.PR_RAISER.tools == []


def test_pr_raiser_cannot_target_main(tmp_path):
    case = tmp_path / "case"
    shutil.copytree(FIX / "min-credit-score-600", case)
    bad = json.loads((case / "pr-raiser.json").read_text())
    bad["branch"] = "main"
    (case / "pr-raiser.json").write_text(json.dumps(bad))
    with pytest.raises(PipelineError, match="pr-raiser returned invalid output"):
        run_pipeline(REPO, (case / "change.patch").read_text(), FakeBackend(case), tmp_path / "ev", "t")


def test_no_pr_flag_skips_the_step(tmp_path):
    case = FIX / "min-credit-score-600"
    backend = FakeBackend(case)
    r = run_pipeline(REPO, (case / "change.patch").read_text(), backend, tmp_path, "t", raise_pr=False)
    assert r.pr is None and "pr-raiser" not in [c.agent for c in backend.calls]

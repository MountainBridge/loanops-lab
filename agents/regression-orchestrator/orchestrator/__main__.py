"""CLI.

  python -m orchestrator --dry-run                      # fixture case min-credit-score-600, no API key
  python -m orchestrator --dry-run --case <fixture-dir-name>     # e.g. recon-tolerance-100 (payments)
  python -m orchestrator --diff my-change.patch         # real run: needs ANTHROPIC_API_KEY
  git diff main -- services/origination-svc | python -m orchestrator --diff -

Evidence lands in evidence/<run-id>/ (git-ignored). Exit code: 0 MERGE, 1 HOLD/NEEDS_HUMAN, 2 pipeline error.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from .backends import BackendError, ClaudeBackend, FakeBackend
from .budget import DEFAULT_DIFF_BUDGET
from .pipeline import PipelineError, run_pipeline

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="orchestrator", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="deterministic fake model from fixtures/<case>/")
    ap.add_argument("--case", default="min-credit-score-600", help="fixture case for --dry-run")
    ap.add_argument("--diff", help="unified diff file ('-' = stdin); defaults to the case's change.patch")
    ap.add_argument("--out", default=str(HERE / "evidence"), help="evidence root directory")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--budget-usd", type=float, default=2.0, help="hard cap for Agent SDK calls (live mode)")
    ap.add_argument("--token-budget", type=int, default=300_000, help="hard cap for Messages API calls (live mode)")
    ap.add_argument("--context-budget", type=int, default=DEFAULT_DIFF_BUDGET,
                    help="max est. tokens of the diff the model sees; cuts are logged to budget.json")
    ap.add_argument("--no-pr", action="store_true", help="skip the pr-raiser step (it never calls GitHub anyway)")
    args = ap.parse_args(argv)

    fixture = HERE / "fixtures" / args.case
    if args.diff == "-":
        diff = sys.stdin.read()
    elif args.diff:
        diff = Path(args.diff).read_text()
    elif args.dry_run:
        diff = (fixture / "change.patch").read_text()
    else:
        ap.error("--diff is required unless --dry-run")

    try:
        if args.dry_run:
            backend = FakeBackend(fixture)
            run_id = f"dryrun-{args.case}"
        else:
            backend = ClaudeBackend(REPO, model=args.model, total_budget_usd=args.budget_usd,
                                    token_budget=args.token_budget)
            run_id = datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%SZ")
        r = run_pipeline(REPO, diff, backend, Path(args.out), run_id, diff_budget=args.context_budget,
                         raise_pr=not args.no_pr)
    except (PipelineError, BackendError) as e:
        print(f"orchestrator: {e}", file=sys.stderr)
        return 2

    print(f"{r.recommendation}: generated {r.generated_passed} passed / {r.generated_failed} failed, "
          f"existing {r.existing_passed} passed / {r.existing_failed} failed")
    for f in r.failures:
        print(f"  FAILED {f}")
    if r.pr:
        print(f"PR proposal ({'draft' if r.pr['draft'] else 'ready'}, not sent): {r.pr['branch']}")
    print(f"evidence: {r.evidence_dir / 'summary.md'}")
    return 0 if r.recommendation == "MERGE" else 1


if __name__ == "__main__":
    sys.exit(main())

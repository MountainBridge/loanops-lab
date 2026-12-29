"""Context-budget guard: keep what we send a model under a token budget, and say what was cut and why.

Context is a budget, not a bucket. A PR diff can carry a 20,000-line lockfile next to a one-line rule change;
sending all of it costs money, slows the call, and buries the signal. The guard keeps the most relevant parts
first and LOGS every cut (evidence/<run>/budget.json), so a reviewer can see exactly what the model did not see.

Important: only the MODEL's view is trimmed. The full diff is still applied to the scratch copy and tested.

Token counts here are an estimate (characters / 4, rounded up), good enough for a guard and free. Live mode
can swap in the exact count from the API's count_tokens endpoint (see backends.ClaudeBackend.count_tokens).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable

DEFAULT_DIFF_BUDGET = 6000  # tokens

# Lower number = keep first. Rules files are why the agent exists; lockfiles almost never matter.
PRIORITY = [
    (re.compile(r"services/origination-svc/app/rules\.py$|payments/Ledger\.java$"), 0, "decision/ledger rules"),
    (re.compile(r"^services/.*\.(py|java|ts)$"), 1, "service source"),
    (re.compile(r"(^|/)(tests?|test)/"), 2, "tests"),
    (re.compile(r"\.(md|txt)$|^docs/"), 4, "docs"),
    (re.compile(r"(package-lock\.json|\.lock|-lock\.yaml)$"), 5, "lockfile"),
]


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / 4)


@dataclass
class BudgetReport:
    budget_tokens: int
    tokens_before: int
    tokens_after: int = 0
    actions: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"budget_tokens": self.budget_tokens, "tokens_before": self.tokens_before,
                "tokens_after": self.tokens_after, "estimator": "chars/4", "actions": self.actions}


def split_diff(diff: str) -> list[tuple[str, str]]:
    """Unified diff -> [(path, section_text)] in original order."""
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    out = []
    for p in parts:
        if not p.strip():
            continue
        m = re.search(r"(?m)^\+\+\+ b/(\S+)", p) or re.search(r"^diff --git a/(\S+)", p)
        out.append((m.group(1) if m else "?", p))
    return out


def priority_of(path: str) -> tuple[int, str]:
    for rx, prio, label in PRIORITY:
        if rx.search(path):
            return prio, label
    return 3, "other"


def trim_diff(diff: str, budget_tokens: int = DEFAULT_DIFF_BUDGET,
              count: Callable[[str], int] = estimate_tokens) -> tuple[str, BudgetReport]:
    report = BudgetReport(budget_tokens, count(diff))
    if report.tokens_before <= budget_tokens:
        report.tokens_after = report.tokens_before
        return diff, report

    sections = split_diff(diff)
    ranked = sorted(range(len(sections)), key=lambda i: (priority_of(sections[i][0])[0], i))
    kept: dict[int, str] = {}
    used = 0
    for i in ranked:
        path, text = sections[i]
        prio, label = priority_of(path)
        cost = count(text)
        if used + cost <= budget_tokens:
            kept[i] = text
            used += cost
            continue
        room = budget_tokens - used
        if prio <= 1 and room > 200:
            # Too big for what's left but too important to drop: keep whole hunks from the top.
            cut, n_dropped = _truncate_hunks(text, room, count)
            kept[i] = cut
            used += count(cut)
            report.actions.append({"action": "truncated", "file": path, "category": label, "hunks_dropped": n_dropped,
                                   "reason": f"{label} kept but {n_dropped} trailing hunk(s) cut to fit {budget_tokens} tokens"})
        else:
            report.actions.append({"action": "dropped", "file": path, "category": label, "tokens": cost,
                                   "reason": f"{label} ({cost} tokens) did not fit the {max(room, 0)} tokens left of {budget_tokens}; "
                                             "higher-priority files (rules > source > tests > other > docs > lockfiles) go first"})
    out = "".join(kept[i] for i in sorted(kept))
    if report.actions:
        out += "\n# [budget-guard] trimmed for the model's view: " + "; ".join(
            f"{a['action']} {a['file']}" for a in report.actions) + "\n"
    report.tokens_after = count(out)
    return out, report


def _truncate_hunks(section: str, room: int, count: Callable[[str], int]) -> tuple[str, int]:
    pieces = re.split(r"(?m)^(?=@@ )", section)
    head, hunks = pieces[0], pieces[1:]
    out, dropped = head, 0
    for h in hunks:
        if count(out + h) <= room:
            out += h
        else:
            dropped += 1
    return out, dropped

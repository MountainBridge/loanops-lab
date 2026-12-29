#!/usr/bin/env python3
"""Which stories are covered by which suites?

Reads story IDs from docs/stories.md, then scans every suite for its own kind of story marker:

  pytest      @pytest.mark.story("LOAN-xxx")            services/origination-svc/tests/*.py
  JUnit       @Story(value = "LOAN-xxx", kind = "...")  services/payments-svc/src/test/java/**/*.java
  Karate      @LOAN-xxx tag above a Scenario           tests/api/src/test/resources/features/*.feature
  Playwright  "@LOAN-xxx" inside the test title         tests/e2e/specs/*.spec.ts
  MCP smoke   "@LOAN-xxx" inside the test title         mcp/loanops-mcp/test/*.ts

Static scan only (nothing is executed), so it is fast and safe for an agent to call.

  python3 tools/coverage_by_story.py            human-readable matrix
  python3 tools/coverage_by_story.py --json     machine-readable (the M4 orchestrator uses this)
  python3 tools/coverage_by_story.py --check    exit 1 if a story has no test, a test names an unknown
                                                story, or docs/stories.md "Covered by" is out of date
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORY = re.compile(r"LOAN-\d{3}")
SUITE_ORDER = ["pytest", "JUnit", "Karate", "Playwright", "MCP"]


def stories_from_docs() -> dict[str, dict]:
    """Parse the table in docs/stories.md -> {id: {type, story, covered_by: set}}."""
    out = {}
    for line in (ROOT / "docs/stories.md").read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and STORY.fullmatch(cells[0]):
            out[cells[0]] = {
                "type": cells[1],
                "story": cells[2],
                "covered_by": {c.strip() for c in cells[3].split(",") if c.strip()},
            }
    return out


def scan_pytest() -> list[tuple[str, str]]:
    hits = []
    for f in sorted((ROOT / "services/origination-svc/tests").glob("test_*.py")):
        for node in ast.walk(ast.parse(f.read_text())):
            if not isinstance(node, ast.FunctionDef):
                continue
            for dec in node.decorator_list:
                # @pytest.mark.story("LOAN-101")
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "story"
                    and dec.args
                    and isinstance(dec.args[0], ast.Constant)
                ):
                    hits.append((dec.args[0].value, f"{f.name}::{node.name}"))
    return hits


def scan_junit() -> list[tuple[str, str]]:
    hits = []
    pat = re.compile(r'@Story\(\s*(?:value\s*=\s*)?"(LOAN-\d{3})"[^)]*\)\s*(?:@\w+\s*)*public\s+void\s+(\w+)')
    for f in sorted((ROOT / "services/payments-svc/src/test/java").rglob("*.java")):
        for sid, method in pat.findall(f.read_text()):
            hits.append((sid, f"{f.stem}#{method}"))
    return hits


def scan_karate() -> list[tuple[str, str]]:
    hits = []
    for f in sorted((ROOT / "tests/api/src/test/resources/features").glob("*.feature")):
        pending: list[str] = []
        for line in f.read_text().splitlines():
            s = line.strip()
            if s.startswith("@"):
                pending += STORY.findall(s)
            elif s.startswith(("Scenario:", "Scenario Outline:")):
                title = s.split(":", 1)[1].strip()
                hits += [(sid, f"{f.name}: {title}") for sid in pending]
                pending = []
    return hits


def scan_titles(folder: str, pattern: str) -> list[tuple[str, str]]:
    """Playwright / node:test style: story tag inside the test title string."""
    hits = []
    base = ROOT / folder
    if not base.exists():
        return hits
    title = re.compile(r"""\btest\(\s*(['"`])(.*?)\1""")
    for f in sorted(base.glob(pattern)):
        for _, t in title.findall(f.read_text()):
            hits += [(sid, f"{f.name}: {t}") for sid in STORY.findall(t)]
    return hits


def collect() -> dict[str, dict[str, list[str]]]:
    suites = {
        "pytest": scan_pytest(),
        "JUnit": scan_junit(),
        "Karate": scan_karate(),
        "Playwright": scan_titles("tests/e2e/specs", "*.spec.ts"),
        "MCP": scan_titles("mcp/loanops-mcp/test", "*.ts"),
    }
    matrix: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for suite, hits in suites.items():
        for sid, test in hits:
            matrix[sid][suite].append(test)
    return matrix


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every test under each story")
    args = ap.parse_args()

    docs = stories_from_docs()
    matrix = collect()

    problems = []
    for sid in docs:
        if sid not in matrix:
            problems.append(f"{sid}: no test in any suite")
    for sid in matrix:
        if sid not in docs:
            problems.append(f"{sid}: tagged in tests but missing from docs/stories.md")
    for sid, meta in docs.items():
        actual = {s for s in matrix.get(sid, {})} - {"MCP"}  # MCP smoke is a bonus, not listed in docs
        if actual != meta["covered_by"]:
            problems.append(
                f"{sid}: docs say covered by {sorted(meta['covered_by'])}, tests show {sorted(actual)}"
            )

    if args.json:
        print(json.dumps({
            "stories": {
                sid: {"type": docs.get(sid, {}).get("type"), "story": docs.get(sid, {}).get("story"),
                      "suites": {s: matrix[sid][s] for s in SUITE_ORDER if s in matrix.get(sid, {})}}
                for sid in sorted(set(docs) | set(matrix))
            },
            "problems": problems,
        }, indent=2))
    else:
        w = 10
        print("story     " + "".join(s.ljust(w + 2) for s in SUITE_ORDER) + "summary")
        for sid in sorted(set(docs) | set(matrix)):
            row = matrix.get(sid, {})
            cells = "".join((str(len(row[s])) if s in row else "-").ljust(w + 2) for s in SUITE_ORDER)
            print(f"{sid:<10}{cells}{docs.get(sid, {}).get('story', '(not in docs)')[:60]}")
            if args.verbose:
                for s in SUITE_ORDER:
                    for t in row.get(s, []):
                        print(f"    {s:<11}{t}")
        print()
        print("numbers = how many tests in that suite carry the story tag; '-' = none")
        print("problems:" if problems else "no problems: every story is covered and docs/stories.md is in sync")
        for p in problems:
            print("  - " + p)

    return 1 if (args.check and problems) else 0


if __name__ == "__main__":
    sys.exit(main())

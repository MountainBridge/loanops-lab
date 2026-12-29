---
name: story-coverage
description: Check which LoanOps stories (LOAN-xxx) are covered by which test suites, and find gaps before adding or changing tests. Use when asked about test coverage by story, before writing a new test, or after changing docs/stories.md.
---

# Story coverage

1. Run `python3 tools/coverage_by_story.py --json` from the repo root. It scans pytest markers, JUnit `@Story`,
   Karate tags, Playwright titles and the MCP smoke test without running anything.
2. Read `problems` first. Each entry is one of: a story with no test, a test naming an unknown story, or a
   "Covered by" column in docs/stories.md that no longer matches the tests.
3. For a gap, pick the cheapest layer that can prove the story (see docs/LEARN.md, "Why each layer exists"):
   rule maths → pytest; HTTP contract → Karate; what a user sees → Playwright.
4. Tag the new test with the story ID and `business` or `technical` in that suite's syntax (docs/stories.md
   lists them), then update the "Covered by" column and re-run with `--check` until it exits 0.

Never invent a story ID; add it to docs/stories.md first and say so.

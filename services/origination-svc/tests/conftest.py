"""Story-marker plumbing.

* Every test must carry ``@pytest.mark.story("LOAN-xxx")`` and ``business`` or ``technical``;
  collection fails otherwise, so an untagged test can never slip in (the M4 agent relies on this).
* ``pytest --story LOAN-102`` runs only the tests for one story.
"""

import re

import pytest

STORY_RE = re.compile(r"^LOAN-\d{3}$")


def pytest_addoption(parser):
    parser.addoption("--story", action="append", default=[], help="only run tests for this story ID (repeatable)")


def pytest_collection_modifyitems(config, items):
    wanted = set(config.getoption("--story"))
    problems, keep, drop = [], [], []
    for item in items:
        marks = [m.args[0] for m in item.iter_markers("story") if m.args]
        kinds = [k for k in ("business", "technical") if item.get_closest_marker(k)]
        if not marks or not all(STORY_RE.match(s) for s in marks):
            problems.append(f"{item.nodeid}: missing or malformed @pytest.mark.story('LOAN-xxx')")
        if len(kinds) != 1:
            problems.append(f"{item.nodeid}: needs exactly one of @pytest.mark.business / @pytest.mark.technical")
        (keep if not wanted or wanted & set(marks) else drop).append(item)
    if problems:
        raise pytest.UsageError("untagged tests:\n  " + "\n  ".join(problems))
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep

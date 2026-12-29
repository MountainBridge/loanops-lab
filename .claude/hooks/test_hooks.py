"""Hook tests: run each hook exactly as Claude Code does (JSON on stdin, decision on stdout).

  python3 -m pytest -q .claude/hooks        (or: make hooks-test)
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent
REPO = HOOKS.parents[1]


def run_hook(name: str, call: dict, env: dict | None = None, project: Path = REPO) -> dict | None:
    e = {k: v for k, v in os.environ.items() if k not in ("LOANOPS_AGENT", "LOANOPS_WRITE_GUARD")}
    e.update({"CLAUDE_PROJECT_DIR": str(project), **(env or {})})
    p = subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(call), capture_output=True, text=True,
                       env=e, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout.strip() else None


def decision(out: dict | None) -> str:
    return out["hookSpecificOutput"]["permissionDecision"] if out else "allow"


AGENT = {"LOANOPS_AGENT": "1"}


def write(path: str) -> dict:
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": "x"}, "cwd": str(REPO)}


def bash(cmd: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(REPO)}


# ------------------------------------------------------------------------------ guard_writes.py
@pytest.mark.parametrize("path", [
    "tests/api/src/test/resources/features/generated.feature",
    "tests/e2e/specs/new.spec.ts",
    "services/origination-svc/tests/test_new.py",
    "services/payments-svc/src/test/java/lab/loanops/payments/NewTest.java",
    str(REPO / "tests/e2e/specs/abs.spec.ts"),
])
def test_agent_may_write_under_test_folders(path):
    assert decision(run_hook("guard_writes.py", write(path), AGENT)) == "allow"


@pytest.mark.parametrize("path", [
    "services/origination-svc/app/rules.py",
    "README.md",
    ".claude/settings.json",
    "tests/../services/origination-svc/app/rules.py",  # traversal is resolved first
    "/etc/passwd",
])
def test_agent_writes_elsewhere_are_denied_with_a_reason(path):
    out = run_hook("guard_writes.py", write(path), AGENT)
    assert decision(out) == "deny"
    assert "agents may only write under" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_symlink_out_of_tests_is_denied(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "tests/escape").symlink_to(tmp_path / "src")
    call = {"tool_name": "Edit", "tool_input": {"file_path": "tests/escape/app.py"}, "cwd": str(tmp_path)}
    assert decision(run_hook("guard_writes.py", call, AGENT, project=tmp_path)) == "deny"


def test_interactive_sessions_are_not_restricted_unless_opted_in():
    assert decision(run_hook("guard_writes.py", write("services/origination-svc/app/rules.py"))) == "allow"
    assert decision(run_hook("guard_writes.py", write("README.md"), {"LOANOPS_WRITE_GUARD": "1"})) == "deny"


@pytest.mark.parametrize("cmd,expected", [
    ("make api", "allow"),
    ("pytest -q 2>&1 | tail -5", "allow"),
    ("echo x > tests/e2e/out.txt", "allow"),
    ("echo MIN_CREDIT_SCORE = 1 >> services/origination-svc/app/rules.py", "deny"),
    ("sed -i 's/580/600/' services/origination-svc/app/rules.py", "deny"),
    ("cat x | tee docs/stories.md", "deny"),
    ("cp /tmp/x.py services/origination-svc/app/rules.py", "deny"),
    ("rm README.md", "deny"),
])
def test_bash_best_effort_write_detection(cmd, expected):
    assert decision(run_hook("guard_writes.py", bash(cmd), AGENT)) == expected


def test_read_tools_are_ignored():
    call = {"tool_name": "Read", "tool_input": {"file_path": "services/origination-svc/app/rules.py"}}
    assert run_hook("guard_writes.py", call, AGENT) is None


# ------------------------------------------------------------------------------ guard_git_push.py (kept)
@pytest.mark.parametrize("cmd,expected", [
    ("git push origin main", "deny"),
    ("git push --force origin regression/x", "deny"),
    ("git push origin regression/min-credit-score-600", "allow"),
    ("git status", "allow"),
])
def test_git_push_guard_still_blocks_main_and_force(cmd, expected):
    assert decision(run_hook("guard_git_push.py", bash(cmd))) == expected


def test_settings_register_all_three_hooks():
    s = json.loads((REPO / ".claude/settings.json").read_text())
    pre = " ".join(h["command"] for m in s["hooks"]["PreToolUse"] for h in m["hooks"])
    post = " ".join(h["command"] for m in s["hooks"]["PostToolUse"] for h in m["hooks"])
    assert "guard_git_push.py" in pre and "guard_writes.py" in pre and "log_tool_call.py" in post
    matchers = {m["matcher"] for m in s["hooks"]["PreToolUse"]}
    assert "Write|Edit|MultiEdit|NotebookEdit|Bash" in matchers


# ------------------------------------------------------------------------------ log_tool_call.py
def test_post_tool_use_logs_a_redacted_line(tmp_path):
    call = {
        "session_id": "abc-123", "tool_name": "Bash", "cwd": str(tmp_path),
        "tool_input": {"command": "curl -H 'Authorization: Bearer abcdefghijklmnop' https://x", "api_key": "sk-ant-api03-SECRETSECRET"},
        "tool_response": {"stdout": "password=hunter2 ok " + "y" * 5000, "is_error": False},
    }
    assert run_hook("log_tool_call.py", call, AGENT, project=tmp_path) is None
    (log,) = (tmp_path / "evidence/tool-calls").glob("*-abc-123.jsonl")
    rec = json.loads(log.read_text().splitlines()[0])
    text = json.dumps(rec)
    assert rec["tool"] == "Bash" and rec["agent"] == "agent"
    assert "SECRETSECRET" not in text and "abcdefghijklmnop" not in text and "hunter2" not in text
    assert rec["input"]["api_key"] == "[REDACTED]"
    assert "truncated" in rec["response"]["stdout"]


def test_logging_failure_never_breaks_the_session(tmp_path):
    blocker = tmp_path / "evidence"
    blocker.write_text("a file where a directory should be")
    p = subprocess.run([sys.executable, str(HOOKS / "log_tool_call.py")], input=json.dumps({"tool_name": "Read"}),
                       capture_output=True, text=True, env={**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)})
    assert p.returncode == 0 and "log_tool_call:" in p.stderr

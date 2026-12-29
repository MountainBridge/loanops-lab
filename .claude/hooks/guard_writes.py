#!/usr/bin/env python3
"""PreToolUse hook (Write|Edit|MultiEdit|NotebookEdit|Bash): agents may only write under test folders.

Active for AGENT sessions: the orchestrator starts every Agent SDK session with LOANOPS_AGENT=1
(backends.ClaudeBackend.agent_options). Set LOANOPS_WRITE_GUARD=1 to turn it on for your own Claude Code session
too. Interactive sessions without either variable are left alone, so you can still edit services by hand.

Allowed write roots (relative to the repo):
  tests/**                       Karate + Playwright
  services/*/tests/**            pytest
  services/*/src/test/**         JUnit
Everything else is denied with a reason the model can read. Paths are resolved first (symlinks, `..`), so
`tests/../services/x.py` and a symlink out of tests/ are both caught.

For Bash this is a best-effort net for the obvious write forms (`>`/`>>` redirects, `tee`, `sed -i`, `cp`/`mv`
destinations, `rm`/`rmdir`). Shell is too expressive to police completely: the real control is not giving
writer agents Bash at all (see orchestrator/agents.py), and the deny rules in .claude/settings.json.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from fnmatch import fnmatch
from pathlib import Path

ALLOWED = ("tests/*", "services/*/tests/*", "services/*/src/test/*")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def active() -> bool:
    return os.environ.get("LOANOPS_AGENT") == "1" or os.environ.get("LOANOPS_WRITE_GUARD") == "1"


def project_root(call: dict) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or call.get("cwd") or ".").resolve()


def allowed(target: str, root: Path, cwd: Path) -> tuple[bool, str]:
    p = Path(target)
    p = (p if p.is_absolute() else cwd / p).resolve()
    try:
        rel = p.relative_to(root).as_posix()
    except ValueError:
        return False, f"{p} is outside the project"
    if any(fnmatch(rel, pat) for pat in ALLOWED):
        return True, rel
    return False, rel


def bash_targets(cmd: str) -> list[str]:
    targets = re.findall(r"(?<![<>])>>?\s*([^\s;&|>]+)", cmd)  # > file, >> file, 2> file (2>&1 has no target)
    for segment in re.split(r"[;&|]+", cmd):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        if not words:
            continue
        prog, args = words[0], [w for w in words[1:] if not w.startswith("-")]
        if prog == "tee" or (prog in ("rm", "rmdir", "touch", "mkdir", "truncate")):
            targets += args
        elif prog in ("cp", "mv", "install", "ln") and args:
            targets.append(args[-1])
        elif prog == "sed" and any(w == "-i" or w.startswith("-i") for w in words[1:]) and args:
            targets.append(args[-1])
    return [t for t in targets if t and not t.startswith("/dev/")]


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))


def main() -> int:
    call = json.load(sys.stdin)
    if not active():
        return 0
    tool = call.get("tool_name", "")
    inp = call.get("tool_input", {}) or {}
    root = project_root(call)
    cwd = Path(call.get("cwd") or root)
    if tool in WRITE_TOOLS:
        targets = [inp.get("file_path") or inp.get("notebook_path") or ""]
    elif tool == "Bash":
        targets = bash_targets(inp.get("command", ""))
    else:
        return 0
    for t in targets:
        if not t:
            deny(f"{tool}: no target path given; agents may only write under {', '.join(ALLOWED)}")
            return 0
        ok, rel = allowed(t, root, cwd)
        if not ok:
            deny(f"{tool} to {rel} blocked: agents may only write under {', '.join(p[:-2] + '/' for p in ALLOWED)}. "
                 "Propose source changes in the evidence pack instead.")
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())

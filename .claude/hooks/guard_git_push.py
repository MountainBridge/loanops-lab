#!/usr/bin/env python3
"""PreToolUse hook (Bash): deny `git push` to main/master and any force push.

Claude Code pipes the pending tool call as JSON on stdin. Printing a `permissionDecision: deny` blocks the
call no matter what the prompt or the model says: a guarantee, not a request. M6 adds a second hook that
blocks agent writes outside tests/.
"""
import json
import re
import sys

call = json.load(sys.stdin)
cmd = call.get("tool_input", {}).get("command", "")
reason = None
if re.search(r"\bgit\s+push\b", cmd):
    if re.search(r"(\s|:)(main|master)\b", cmd):
        reason = "pushing to main/master is blocked; open a PR from a branch"
    elif re.search(r"\s(--force|-f|--force-with-lease)\b", cmd):
        reason = "force push is blocked"
if reason:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))
sys.exit(0)

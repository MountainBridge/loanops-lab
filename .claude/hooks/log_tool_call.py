#!/usr/bin/env python3
"""PostToolUse hook (all tools): append one redacted JSON line per tool call to evidence/tool-calls/.

An audit trail of what an agent actually did, next to the evidence pack it produced. Logging must never break
the session, so every failure is reported on stderr and the hook still exits 0.

Redaction (DVA-C03 2.3.5): values under secret-looking keys, Anthropic/AWS/GitHub-style tokens, bearer headers
and password=... pairs are replaced with "[REDACTED]" BEFORE anything touches disk; long outputs are truncated.
File: evidence/tool-calls/<YYYY-MM-DD>-<session>.jsonl (evidence/ is git-ignored).
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_CHARS = 2000
SECRET_KEY = re.compile(r"(api[_-]?key|token|secret|password|passwd|authorization|credential|session[_-]?cookie)", re.I)
SECRET_VALUE = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*[=:]\s*[^\s,;\"']+"),
]


def redact(value, key: str = ""):
    if key and SECRET_KEY.search(key) and not isinstance(value, (dict, list)):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        for rx in SECRET_VALUE:
            value = rx.sub("[REDACTED]", value)
        return value if len(value) <= MAX_CHARS else value[:MAX_CHARS] + f"…[truncated {len(value) - MAX_CHARS} chars]"
    return value


def main() -> int:
    try:
        call = json.load(sys.stdin)
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or call.get("cwd") or ".")
        session = re.sub(r"[^A-Za-z0-9_-]", "", str(call.get("session_id", "nosession")))[:40] or "nosession"
        now = datetime.now(timezone.utc)
        out = root / "evidence" / "tool-calls" / f"{now:%Y-%m-%d}-{session}.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        resp = call.get("tool_response")
        record = {
            "ts": now.isoformat(timespec="seconds"),
            "session": session,
            "agent": "agent" if os.environ.get("LOANOPS_AGENT") == "1" else "interactive",
            "tool": call.get("tool_name"),
            "input": redact(call.get("tool_input", {})),
            "response": redact(resp if isinstance(resp, (dict, list)) else str(resp)),
            "is_error": bool(isinstance(resp, dict) and (resp.get("is_error") or resp.get("isError"))),
        }
        with out.open("a") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:  # never break the session over logging, but never hide it either
        print(f"log_tool_call: {type(e).__name__}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

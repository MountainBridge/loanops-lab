"""Model backends. The pipeline only ever calls `backend.run(spec, handoff, schema, prefix=...)`.

* FakeBackend   - deterministic: replays fixture JSON per subagent. Used by --dry-run, the unit tests and the
                  evals, so everything runs with no API key, no network and no cost.
* ClaudeBackend - real. Two call styles, chosen per subagent (`SubagentSpec.api`):
    - "agent":    one Claude Agent SDK `query()` per call, a fresh session (context isolation) with the
                  subagent's system prompt, tool allow-list, turn cap, budget cap and JSON-schema output.
    - "messages": one Messages API call with a STRICT tool and `tool_choice` forcing that tool, plus a
                  cached system prefix (prompt caching). Used where the job is "read context, emit JSON".

Every call records token usage (input / cache write / cache read / output) on its `Call`, so the evidence
pack can show what caching saved. Dry-run numbers come from fixtures and are labelled "fixture".
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .agents import SubagentSpec
from .strict import strict_tool_schema

USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
DEFAULT_MESSAGES_MODEL = "claude-sonnet-5-6"
MODEL_ALIASES = {"sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6", "haiku": "claude-haiku-5-5"}


class BackendError(RuntimeError):
    """A subagent call failed. Raised, never swallowed: the pipeline stops and reports it."""


@dataclass
class Call:
    agent: str
    handoff: str
    prefix: str | None = None
    cost_usd: float = 0.0
    usage: dict[str, int] = field(default_factory=dict)


class Backend(Protocol):
    calls: list[Call]
    usage_source: str

    def run(self, spec: SubagentSpec, handoff: str, schema: dict | None, prefix: str | None = None) -> Any: ...


def _usage_from(obj: Any) -> dict[str, int]:
    """Normalise an SDK usage object or dict to our four keys (missing -> 0)."""
    if obj is None:
        return {}
    get = obj.get if isinstance(obj, dict) else (lambda k, d=None: getattr(obj, k, d))
    return {k: int(get(k, 0) or 0) for k in USAGE_KEYS}


@dataclass
class FakeBackend:
    """Replays fixtures/<case>/<agent>.json (or an in-memory `responses` dict, used by the evals).

    A JSON *list* is a script: call N gets element N (the last one repeats). That is how the tests exercise
    the validation-retry loop: element 0 is deliberately malformed output.

    Token usage: `usage.json` in the fixture dir (same list-per-agent shape) holds recorded numbers, labelled
    "fixture". Without it, usage is ESTIMATED from text length (chars/4) with a simple cache model (first call
    with a given prefix writes it, later calls read it) and labelled "estimate".
    """

    fixture_dir: Path | None = None
    responses: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    calls: list[Call] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.usage is None and self.fixture_dir and (self.fixture_dir / "usage.json").exists():
            self.usage = json.loads((self.fixture_dir / "usage.json").read_text())
        self._seen_prefixes: set[str] = set()

    @property
    def usage_source(self) -> str:
        return "fixture" if self.usage else "estimate"

    def run(self, spec: SubagentSpec, handoff: str, schema: dict | None, prefix: str | None = None) -> Any:
        n = sum(1 for c in self.calls if c.agent == spec.name)
        call = Call(spec.name, handoff, prefix)
        self.calls.append(call)
        data = self._response(spec.name)
        if isinstance(data, list):
            data = data[min(n, len(data) - 1)]
        call.usage = self._usage(spec.name, n, handoff, prefix, data)
        return data  # may be a str (raw model text) or a dict, exactly like a real model's output

    def _response(self, agent: str) -> Any:
        if self.responses is not None:
            if agent not in self.responses:
                raise BackendError(f"dry-run has no response for subagent {agent!r}")
            return json.loads(json.dumps(self.responses[agent]))  # copy: callers may mutate
        path = (self.fixture_dir or Path(".")) / f"{agent}.json"
        if not path.exists():
            raise BackendError(f"dry-run has no fixture for subagent {agent!r} ({path})")
        return json.loads(path.read_text())

    def _usage(self, agent: str, n: int, handoff: str, prefix: str | None, out: Any) -> dict[str, int]:
        if self.usage:
            rows = self.usage.get(agent)
            if rows is None:
                return {}
            row = rows[min(n, len(rows) - 1)] if isinstance(rows, list) else rows
            return {k: int(row.get(k, 0)) for k in USAGE_KEYS}
        from .budget import estimate_tokens
        u = {"input_tokens": estimate_tokens(handoff), "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0, "output_tokens": estimate_tokens(json.dumps(out))}
        if prefix:
            key = "cache_read_input_tokens" if prefix in self._seen_prefixes else "cache_creation_input_tokens"
            u[key] = estimate_tokens(prefix)
            self._seen_prefixes.add(prefix)
        return u


@dataclass
class ClaudeBackend:
    """Calls Claude (needs ANTHROPIC_API_KEY; "agent" calls also need the `claude` CLI)."""

    repo: Path
    model: str = "sonnet"
    total_budget_usd: float = 2.00
    token_budget: int = 300_000  # hard cap on tokens across "messages" calls (they report tokens, not dollars)
    client: Any = None  # anthropic.Anthropic(); injectable so live mode is unit-testable without a key
    calls: list[Call] = field(default_factory=list)
    usage_source: str = "live"

    def __post_init__(self) -> None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise BackendError("ANTHROPIC_API_KEY is not set; use --dry-run to run on fixtures instead")

    @property
    def spent_usd(self) -> float:
        return sum(c.cost_usd for c in self.calls)

    @property
    def spent_tokens(self) -> int:
        return sum(sum(c.usage.get(k, 0) for k in USAGE_KEYS) for c in self.calls)

    def run(self, spec: SubagentSpec, handoff: str, schema: dict | None, prefix: str | None = None) -> Any:
        if self.spent_usd >= self.total_budget_usd:
            raise BackendError(f"run budget ${self.total_budget_usd:.2f} exhausted before {spec.name}")
        if self.spent_tokens >= self.token_budget:
            raise BackendError(f"token budget {self.token_budget} exhausted before {spec.name}")
        if spec.api == "messages":
            return self._run_messages(spec, handoff, schema, prefix)
        return asyncio.run(self._run_agent(spec, handoff, schema, prefix))

    # ---- Messages API: strict tool + forced tool_choice + cached prefix ------------------------------------
    def messages_request(self, spec: SubagentSpec, handoff: str, schema: dict, prefix: str | None) -> dict:
        """The exact request body. Separate from the call so tests can inspect it."""
        if not spec.tool_name:
            raise BackendError(f"{spec.name}: messages api needs a tool_name for structured output")
        system = [{"type": "text", "text": spec.prompt}]
        if prefix:
            system.append({"type": "text", "text": prefix})
        system[-1]["cache_control"] = {"type": "ephemeral"}  # breakpoint: tools + system are the cached prefix
        return {
            "model": MODEL_ALIASES.get(self.model, self.model),
            "max_tokens": spec.max_output_tokens,
            "system": system,
            "tools": [{
                "name": spec.tool_name,
                "description": spec.description,
                "input_schema": strict_tool_schema(schema),
                "strict": True,  # the API constrains the tool input to the schema
            }],
            "tool_choice": {"type": "tool", "name": spec.tool_name},  # forced: the only possible reply is this call
            "messages": [{"role": "user", "content": handoff}],
        }

    def _client(self):
        if self.client is None:
            import anthropic

            self.client = anthropic.Anthropic()
        return self.client

    def _run_messages(self, spec: SubagentSpec, handoff: str, schema: dict | None, prefix: str | None) -> Any:
        if schema is None:
            raise BackendError(f"{spec.name}: messages api is only used for schema-bound output")
        call = Call(spec.name, handoff, prefix)
        self.calls.append(call)
        try:
            resp = self._client().messages.create(**self.messages_request(spec, handoff, schema, prefix))
        except Exception as e:  # network/auth/rate limit: surface it, don't retry blindly
            raise BackendError(f"{spec.name}: Messages API call failed: {type(e).__name__}: {e}") from e
        call.usage = _usage_from(getattr(resp, "usage", None))
        stop = getattr(resp, "stop_reason", None)
        if stop == "schema_enforcement_failed":
            raise BackendError(f"{spec.name}: schema_enforcement_failed; response discarded (do not run its calls)")
        for block in getattr(resp, "content", []):
            if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == spec.tool_name:
                return block.input
        # No tool call (e.g. stop_reason max_tokens): hand the text back so ask() reports it and retries once.
        text = "".join(getattr(b, "text", "") for b in getattr(resp, "content", []))
        return text or f"(no {spec.tool_name} call; stop_reason={stop})"

    def count_tokens(self, spec: SubagentSpec, handoff: str, schema: dict, prefix: str | None) -> int:
        """Exact input-token count for a request (free endpoint). Optional upgrade for the budget guard."""
        body = self.messages_request(spec, handoff, schema, prefix)
        body.pop("max_tokens")
        return self._client().messages.count_tokens(**body).input_tokens

    # ---- Agent SDK: a fresh agent session with tools ---------------------------------------------------------
    def agent_options(self, spec: SubagentSpec, schema: dict | None, prefix: str | None):
        from claude_agent_sdk import ClaudeAgentOptions

        prompt = spec.prompt + (f"\n\n{prefix}" if prefix else "")
        return ClaudeAgentOptions(
            system_prompt=prompt,
            tools=spec.tools,  # the only tools that exist for this session
            allowed_tools=spec.tools,  # ...and they run without a permission prompt
            permission_mode="dontAsk",  # anything else is denied, not asked
            mcp_servers=str(self.repo / ".mcp.json") if spec.mcp_servers else {},
            cwd=str(self.repo),
            model=self.model,
            max_turns=spec.max_turns,
            max_budget_usd=min(spec.max_budget_usd, self.total_budget_usd - self.spent_usd),
            output_format={"type": "json_schema", "schema": schema} if schema else None,
            setting_sources=["project"],  # CLAUDE.md + .claude/settings.json deny rules + hooks
            env={"LOANOPS_AGENT": "1"},  # turns on the write guard hook (writes only under tests/)
        )

    async def _run_agent(self, spec: SubagentSpec, handoff: str, schema: dict | None, prefix: str | None) -> Any:
        from claude_agent_sdk import ResultMessage, query

        options = self.agent_options(spec, schema, prefix)
        call = Call(spec.name, handoff, prefix)
        self.calls.append(call)
        result: ResultMessage | None = None
        async for msg in query(prompt=handoff, options=options):
            if isinstance(msg, ResultMessage):
                result = msg
        if result is None:
            raise BackendError(f"{spec.name}: no result message")
        call.cost_usd = result.total_cost_usd or 0.0
        call.usage = _usage_from(result.usage)
        if result.is_error:
            raise BackendError(f"{spec.name} failed ({result.subtype}): {result.errors or result.result}")
        return result.structured_output if schema else result.result


def agentic_options(repo: Path, model: str = "sonnet", budget_usd: float = 2.0):
    """Options for the MODEL-driven variant: one orchestrator agent that delegates via the Agent tool.

    Not used by the working path (which keeps step order in code), but this is the shape you'd use when
    the next step genuinely depends on what was found. Compare the two in docs/LEARN.md.
    """
    from claude_agent_sdk import ClaudeAgentOptions

    from .agents import ORCHESTRATOR_PROMPT, agent_definitions

    return ClaudeAgentOptions(
        system_prompt=ORCHESTRATOR_PROMPT,
        agents=agent_definitions(),
        tools=["Agent", "Read"],  # the orchestrator delegates and reads; subagents do the rest
        allowed_tools=["Agent", "Read"],
        permission_mode="dontAsk",
        mcp_servers=str(repo / ".mcp.json"),
        cwd=str(repo),
        model=model,
        max_turns=20,
        max_budget_usd=budget_usd,
        setting_sources=["project"],
        env={"LOANOPS_AGENT": "1"},
    )

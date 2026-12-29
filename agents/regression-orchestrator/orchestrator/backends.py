"""Model backends. The pipeline only ever calls `backend.run(spec, handoff, schema)`.

* FakeBackend  - deterministic: replays fixture JSON per subagent. Used by --dry-run and the unit tests,
                 so the whole pipeline runs with no API key, no network and no cost.
* ClaudeBackend - real: one Claude Agent SDK `query()` per subagent call, each a fresh session (context
                 isolation) with that subagent's system prompt, tool allow-list, turn cap, budget cap and a
                 JSON-schema `output_format`.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .agents import SubagentSpec


class BackendError(RuntimeError):
    """A subagent call failed. Raised, never swallowed: the pipeline stops and reports it."""


@dataclass
class Call:
    agent: str
    handoff: str
    cost_usd: float = 0.0


class Backend(Protocol):
    calls: list[Call]

    def run(self, spec: SubagentSpec, handoff: str, schema: dict | None) -> Any: ...


@dataclass
class FakeBackend:
    """Replays fixtures/<case>/<agent>.json.

    A file holding a JSON *list* is a script: call N gets element N (the last one repeats). That is how the
    tests exercise the validation-retry loop: element 0 is deliberately malformed output.
    """

    fixture_dir: Path
    calls: list[Call] = field(default_factory=list)

    def run(self, spec: SubagentSpec, handoff: str, schema: dict | None) -> Any:
        n = sum(1 for c in self.calls if c.agent == spec.name)
        self.calls.append(Call(spec.name, handoff))
        path = self.fixture_dir / f"{spec.name}.json"
        if not path.exists():
            raise BackendError(f"dry-run has no fixture for subagent {spec.name!r} ({path})")
        data = json.loads(path.read_text())
        if isinstance(data, list):
            data = data[min(n, len(data) - 1)]
        return data  # may be a str (raw model text) or a dict, exactly like a real model's output


@dataclass
class ClaudeBackend:
    """Calls Claude through the Agent SDK (needs ANTHROPIC_API_KEY and the `claude` CLI)."""

    repo: Path
    model: str = "sonnet"
    total_budget_usd: float = 2.00
    calls: list[Call] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise BackendError("ANTHROPIC_API_KEY is not set; use --dry-run to run on fixtures instead")

    @property
    def spent_usd(self) -> float:
        return sum(c.cost_usd for c in self.calls)

    def run(self, spec: SubagentSpec, handoff: str, schema: dict | None) -> Any:
        if self.spent_usd >= self.total_budget_usd:
            raise BackendError(f"run budget ${self.total_budget_usd:.2f} exhausted before {spec.name}")
        return asyncio.run(self._run(spec, handoff, schema))

    async def _run(self, spec: SubagentSpec, handoff: str, schema: dict | None) -> Any:
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

        options = ClaudeAgentOptions(
            system_prompt=spec.prompt,
            tools=spec.tools,  # the only tools that exist for this session
            allowed_tools=spec.tools,  # ...and they run without a permission prompt
            permission_mode="dontAsk",  # anything else is denied, not asked
            mcp_servers=str(self.repo / ".mcp.json") if spec.mcp_servers else {},
            cwd=str(self.repo),
            model=self.model,
            max_turns=spec.max_turns,
            max_budget_usd=min(spec.max_budget_usd, self.total_budget_usd - self.spent_usd),
            output_format={"type": "json_schema", "schema": schema} if schema else None,
            setting_sources=["project"],  # pick up CLAUDE.md + .claude/settings.json deny rules
        )
        call = Call(spec.name, handoff)
        self.calls.append(call)
        result: ResultMessage | None = None
        async for msg in query(prompt=handoff, options=options):
            if isinstance(msg, ResultMessage):
                result = msg
        if result is None:
            raise BackendError(f"{spec.name}: no result message")
        call.cost_usd = result.total_cost_usd or 0.0
        if result.is_error:
            raise BackendError(f"{spec.name} failed ({result.subtype}): {result.errors or result.result}")
        return result.structured_output if schema else result.result


def agentic_options(repo: Path, model: str = "sonnet", budget_usd: float = 2.0):
    """Options for the MODEL-driven variant: one orchestrator agent that delegates via the Agent tool.

    Not used by the M4 working path (which keeps step order in code), but this is the shape you'd use when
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
    )

"""Subagent definitions: who does what, with which tools, and what they hand back.

Exam concepts on display here:
  * Context isolation - each subagent starts with a FRESH context. It only knows what the handoff prompt
    tells it, so every handoff passes the facts explicitly (diff, prior JSON) instead of "see above".
  * Tool restriction - each subagent gets the smallest tool set for its job (least privilege).
    No subagent gets the Agent/Task tool, so delegation depth is capped at 1.
  * Structured handoffs - each subagent returns JSON matching a schema in schemas/, validated in code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from claude_agent_sdk import AgentDefinition


@dataclass(frozen=True)
class SubagentSpec:
    name: str
    description: str  # what the orchestrator reads when deciding whom to delegate to
    prompt: str  # the subagent's system prompt
    tools: list[str]
    schema: str | None  # file in schemas/ the output must match; None = free text
    max_turns: int = 8
    max_budget_usd: float = 0.50
    mcp_servers: list[str] = field(default_factory=list)

    def as_agent_definition(self) -> AgentDefinition:
        return AgentDefinition(
            description=self.description,
            prompt=self.prompt,
            tools=self.tools,
            model="sonnet",
            maxTurns=self.max_turns,
            mcpServers=self.mcp_servers or None,
        )


CONTEXT_READER = SubagentSpec(
    name="context-reader",
    description="Read-only. Given a PR diff, reports which decision rules changed and which story IDs they touch.",
    prompt=(
        "You are the context-reader for LoanOps Lab, a mock loan-origination platform.\n"
        "You get a unified diff. Work out exactly which rules changed and which stories in docs/stories.md they "
        "affect. Read services/origination-svc/app/rules.py and docs/stories.md to confirm; never guess story IDs.\n"
        "Report constants as strings exactly as written in the code (e.g. '580'). Only list stories that exist.\n"
        "Return ONLY the JSON object required by the output schema."
    ),
    tools=["Read", "Grep", "Glob"],
    schema="context.schema.json",
    max_turns=6,
    max_budget_usd=0.25,
)

SCENARIO_WRITER = SubagentSpec(
    name="scenario-writer",
    description="Turns a rule change into boundary + blast-radius regression scenarios as strict JSON.",
    prompt=(
        "You are the scenario-writer for LoanOps Lab. Input: a rule change summary and the synthetic personas.\n"
        "Write regression scenarios that prove the NEW policy, using this checklist:\n"
        "  1. one value just below the new boundary, 2. exactly on it, 3. the OLD boundary (regression guard),\n"
        "  4. one unaffected case far from the boundary (blast radius).\n"
        "Expected outcomes come from the policy (read policy://rules), NEVER from running the code: the code is\n"
        "what we are testing. Base each scenario on a persona name from the input and override only the fields\n"
        "you need. Use story IDs from the context-reader handoff. IDs are SCN-001, SCN-002, ...\n"
        "Return ONLY the JSON object required by the output schema."
    ),
    tools=["Read", "ReadMcpResourceTool", "ListMcpResourcesTool"],
    schema="scenarios.schema.json",
    max_turns=6,
    max_budget_usd=0.50,
    mcp_servers=["loanops"],
)

TEST_WRITER = SubagentSpec(
    name="test-writer",
    description="Writes Playwright/Karate tests for scenarios a code renderer cannot express (UI journeys).",
    prompt=(
        "You are the test-writer. Write tests ONLY under tests/ (Karate features or Playwright specs). Every test "
        "carries the scenario's @LOAN-xxx tag and @business or @technical. Select UI elements by data-testid only."
    ),
    tools=["Read", "Grep", "Glob", "Write", "Edit"],
    schema=None,
    max_turns=12,
)

TEST_RUNNER = SubagentSpec(
    name="test-runner",
    description="Runs the regression suites via make targets and reports pass/fail per story. Never edits files.",
    prompt=(
        "You are the test-runner. Run only the make targets you are told to (make unit, make api, make e2e, "
        "make coverage). Report failures verbatim; do not fix code or tests."
    ),
    tools=["Bash", "Read"],
    schema=None,
    max_turns=6,
)

EVIDENCE_PACKER = SubagentSpec(
    name="evidence-packer",
    description="Summarises a regression run into a short, honest headline, risk notes and a recommendation.",
    prompt=(
        "You are the evidence-packer. You get the rule change, the scenarios and the raw test results. Write a "
        "one-line headline, up to 6 risk notes, and a recommendation: MERGE only if every test passed, HOLD if "
        "anything failed, NEEDS_HUMAN if results are ambiguous. Quote failing test names exactly. Never soften "
        "a failure. Return ONLY the JSON object required by the output schema."
    ),
    tools=[],  # everything it needs is in the handoff
    schema="evidence.schema.json",
    max_turns=2,
    max_budget_usd=0.15,
)

PR_RAISER = SubagentSpec(
    name="pr-raiser",
    description="(M6, stub) Opens a PR with generated tests and the evidence pack. Never pushes to main.",
    prompt="You are the pr-raiser. Not enabled until M6 adds the PreToolUse hook that blocks pushes to main.",
    tools=[],
    schema=None,
)

SUBAGENTS: dict[str, SubagentSpec] = {
    s.name: s for s in (CONTEXT_READER, SCENARIO_WRITER, TEST_WRITER, TEST_RUNNER, EVIDENCE_PACKER, PR_RAISER)
}

ORCHESTRATOR_PROMPT = (
    "You are the LoanOps regression orchestrator. For a PR diff: (1) delegate to context-reader, (2) pass its "
    "JSON to scenario-writer, (3) delegate test writing/running, (4) give everything to evidence-packer.\n"
    "Pass facts explicitly in every handoff; subagents do not see this conversation. Do not do the subagents' "
    "work yourself. Stop and report if any subagent returns an error; never invent a result."
)


def agent_definitions() -> dict[str, AgentDefinition]:
    """For the model-driven variant (an orchestrator agent delegating via the Agent tool)."""
    return {name: spec.as_agent_definition() for name, spec in SUBAGENTS.items() if name != "pr-raiser"}

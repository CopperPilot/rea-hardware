"""Known ACP agents. Override any command with REA_HW_AGENT_<NAME>_CMD (shell-quoted)."""

from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass, field


@dataclass
class AgentSpec:
    name: str
    command: list[str]
    description: str
    # ACP session config options to set if the agent offers them, in order of preference.
    effort_option: str | None = None
    effort_values: list[str] = field(default_factory=list)
    mode_option: str | None = None
    mode_value: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    images: bool = True

    def available(self) -> bool:
        return shutil.which(self.command[0]) is not None


AGENTS: dict[str, AgentSpec] = {
    "copper-pilot": AgentSpec(
        name="copper-pilot",
        command=["copper-pilot", "acp"],
        description="CopperPilot hosted hardware agent (KiCad-native). Default.",
        effort_option="effort",
        effort_values=["intelligence", "balanced"],
        mode_option="mode",
        mode_value="agent",
        images=False,  # copper-pilot re-saves attachments and re-reads them; paths in the prompt are faster
    ),
    "claude": AgentSpec(
        name="claude",
        command=["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
        description="Claude Code over ACP (needs Node and a Claude login).",
        mode_option="mode",
        mode_value="bypassPermissions",
        # v176: a long command (hs-route, gates) must finish inside the turn. Claude Code moves commands past its 2-min
        # Bash timeout to the background and ends the turn to wait; each early end is a pipeline fix round, and the
        # tau-zero study lost its three rounds in 60 s with the router still running (fix_no_gain at 160 s).
        env={"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "BASH_DEFAULT_TIMEOUT_MS": "2400000",
             "BASH_MAX_TIMEOUT_MS": "2700000"},
    ),
    "codex": AgentSpec(
        name="codex",
        command=["npx", "-y", "@agentclientprotocol/codex-acp"],
        description="OpenAI Codex over ACP (needs Node and a Codex login).",
    ),
    "gemini": AgentSpec(
        name="gemini",
        command=["npx", "-y", "@google/gemini-cli", "--experimental-acp"],
        description="Gemini CLI in ACP mode.",
    ),
    "cursor": AgentSpec(
        name="cursor",
        command=["cursor-agent", "acp"],
        description="Cursor agent CLI in ACP mode (set REA_HW_AGENT_CURSOR_CMD if your build differs).",
    ),
}


def resolve_agent(name: str) -> AgentSpec:
    key = name.lower()
    custom = os.environ.get(f"REA_HW_AGENT_{key.upper().replace('-', '_')}_CMD")
    if key in AGENTS:
        spec = AGENTS[key]
        if custom:
            spec = AgentSpec(**{**spec.__dict__, "command": shlex.split(custom)})
        return spec
    if custom:
        return AgentSpec(name=key, command=shlex.split(custom), description="custom ACP agent")
    if " " in name or "/" in name:
        return AgentSpec(name="custom", command=shlex.split(name), description="custom ACP agent command")
    raise KeyError(f"unknown agent '{name}'; known: {sorted(AGENTS)} or set REA_HW_AGENT_{key.upper()}_CMD")

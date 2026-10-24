"""ACP sub-agent runner. rea-hardware is an ACP *client*: it launches coding agents (copper-pilot by
default; Claude, Codex, Gemini, Cursor optional) and drives them through the build phases."""

from .agents import AGENTS, AgentSpec, resolve_agent
from .client import AgentSession, TaskResult, run_task

__all__ = ["AGENTS", "AgentSpec", "AgentSession", "TaskResult", "resolve_agent", "run_task"]

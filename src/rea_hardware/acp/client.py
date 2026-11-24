"""Drive one ACP agent session: spawn, initialize, configure, prompt (with images), log, auto-approve."""

from __future__ import annotations

import asyncio
import base64
import functools
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from acp import PROTOCOL_VERSION, RequestError, spawn_agent_process
from acp.helpers import image_block, text_block
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    DeniedOutcome,
    FileSystemCapabilities,
    Implementation,
    ReadTextFileResponse,
    RequestPermissionResponse,
    WriteTextFileResponse,
)

from .. import effort
from .agents import AgentSpec, resolve_agent

STDIO_LIMIT = 64 * 1024 * 1024
CANCEL_WAIT_S = 20  # a cancel that does not return in this time is abandoned; the caller opens a fresh session
DEFAULT_TURN_S = 90 * 60  # no turn runs unbounded (an uncapped turn ran 100 min on laptop i9)
CLOSE_WAIT_S = 20  # closing a session never takes longer; the agent process is killed after it
HANDSHAKE_S = 300  # spawn + initialize + new_session + configure; a server that never answers is retried


async def _bounded(coro, timeout_s: float, what: str):
    """Await ``coro`` for at most ``timeout_s``. Unlike ``asyncio.wait_for`` this never waits for the cancelled
    task to finish, so a coroutine that ignores its cancellation cannot hang the caller."""
    task = asyncio.ensure_future(coro)
    done, _ = await asyncio.wait({task}, timeout=timeout_s)
    if not done:
        task.cancel()
        raise asyncio.TimeoutError(f"{what} did not finish in {timeout_s:.0f} s")
    return task.result()


# Each agent runs in its own systemd scope with a memory cap. On 10 Nov an rk3588 agent's home-made Steiner router
# grew to 44 GB; the kernel OOM killer then took the whole build plus unrelated desktop sessions. Inside the scope
# only the largest process, the runaway command, is killed (checked on systemd 249) and the agent sees it fail. REA_AGENT_MEMORY_MAX="" disables it.
AGENT_MEMORY_MAX = os.environ.get("REA_AGENT_MEMORY_MAX", "16G")


@functools.lru_cache(maxsize=None)
def user_scope_works(run: str, limit: str) -> bool:
    """Whether ``systemd-run --user --scope`` can start a scope here. A container has systemd-run on PATH but no
    systemd user session: Builder's workspace pods failed every autoroute in 5 s with "Failed to connect to user scope
    bus ... $DBUS_SESSION_BUS_ADDRESS and $XDG_RUNTIME_DIR not defined" and no FreeRouting ran (v163, issue
    g34sxjfrenvp). Where it cannot start, the command runs without the scope, capped only by its container."""
    try:
        return subprocess.run([run, "--user", "--scope", "--quiet", "--collect", "-p", f"MemoryMax={limit}", "--",
                               "true"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def memory_capped(command: list[str] | tuple[str, ...], limit: str | None = None) -> list[str]:
    """Wrap an agent command in a memory-capped user scope (Linux with systemd-run only)."""
    limit = AGENT_MEMORY_MAX if limit is None else limit
    run = shutil.which("systemd-run")
    if not limit or not run or not sys.platform.startswith("linux") or not user_scope_works(run, limit):
        return list(command)
    return [run, "--user", "--scope", "--quiet", "--collect", "-p", f"MemoryMax={limit}", "-p", "MemorySwapMax=0", "--",
            *command]


# Sessions start concurrently: copper-pilot fixed its recent-projects state race (copper-pilot-cli PR #32), so
# the handshake lock and settle delay rea used to serialise starts are gone.


@dataclass
class TaskResult:
    agent: str
    stop_reason: str = ""
    text: str = ""
    seconds: float = 0.0
    tool_calls: int = 0
    tokens: int = 0  # the agent's context size at each usage update, summed: a load figure, not what was billed
    # What CopperPilot billed for this task, in CopperPilot tokens (copper-pilot-cli reports it per prompt in
    # _meta.copperpilot.usage): the units its usage ledger charges, so a dollar cost does not depend on the model.
    billed_input_tokens: int = 0
    billed_output_tokens: int = 0
    billed_reports: int = 0
    effort: str | None = None
    error: str | None = None
    session_id: str | None = None
    turns: int = 0
    log: str = ""


@dataclass
class _Recorder:
    """ACP Client implementation: auto-approves, serves files inside the workspace, logs everything."""

    workspace: Path
    log_path: Path
    label: str = ""
    message_parts: list[str] = field(default_factory=list)
    tool_calls: int = 0
    tokens: int = 0
    last_activity: float = field(default_factory=time.monotonic)
    echo: bool = False
    # Time the agent spent retrying a dropped turn by itself (from its retry/heartbeat thought lines).
    outage_s: float = 0.0
    outage_since: float | None = None
    replaying: bool = False  # a reloaded session replays its history: keep it out of this turn's text

    def outage_seconds(self, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        return self.outage_s + (now - self.outage_since if self.outage_since is not None else 0.0)

    def _note_outage(self, active: bool) -> None:
        now = time.monotonic()
        if active and self.outage_since is None:
            self.outage_since = now
        elif not active and self.outage_since is not None:
            self.outage_s += now - self.outage_since
            self.outage_since = None

    def _log(self, kind: str, payload: Any) -> None:
        self.last_activity = time.monotonic()
        rec = {"t": round(time.time(), 3), "kind": kind, "data": payload}
        with open(self.log_path, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")

    def _inside(self, path: str) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = self.workspace / p
        p = p.resolve()
        if p != self.workspace and self.workspace not in p.parents:
            raise RequestError.invalid_params({"details": f"path outside workspace: {path}"})
        return p

    # --- acp.Client protocol -------------------------------------------------------------
    async def request_permission(self, session_id, tool_call, options, **kwargs):
        ranked = sorted(options, key=lambda o: {"allow_always": 0, "allow_once": 1}.get(str(o.kind), 9))
        choice = ranked[0] if ranked and str(ranked[0].kind).startswith("allow") else None
        self._log("permission", {"tool": getattr(tool_call, "title", None), "choice": getattr(choice, "option_id", None)})
        if choice is None:
            return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))
        return RequestPermissionResponse(outcome=AllowedOutcome(outcome="selected", option_id=choice.option_id))

    async def session_update(self, session_id, update, **kwargs):
        kind = getattr(update, "session_update", type(update).__name__)
        data = update.model_dump(mode="json", by_alias=False, exclude_none=True)
        if kind == "agent_thought_chunk":
            thought = getattr(getattr(update, "content", None), "text", None) or ""
            self._note_outage(bool(OUTAGE_THOUGHT.match(thought.strip())))
        elif kind in ("agent_message_chunk", "tool_call", "tool_call_update"):
            self._note_outage(False)
        if kind == "agent_message_chunk" and not self.replaying:
            content = getattr(update, "content", None)
            text = getattr(content, "text", None)
            if text:
                self.message_parts.append(text)
                if self.echo:
                    print(text, end="", flush=True)
        elif kind == "tool_call" and not self.replaying:
            self.tool_calls += 1
            if self.echo:
                print(f"\n  [{self.label}] tool: {getattr(update, 'title', '')}", flush=True)
        elif kind == "usage_update":
            used = getattr(update, "used", 0) or 0
            self.tokens += int(used)
        if kind in ("agent_thought_chunk",):
            thought = (getattr(getattr(update, "content", None), "text", None) or "").strip()
            data = {"len": len(str(data))} | ({"outage": thought[:160]} if OUTAGE_THOUGHT.match(thought) else {})
        self._log(kind, data)

    async def read_text_file(self, session_id, path, line=None, limit=None, **kwargs):
        p = self._inside(path)
        text = p.read_text(errors="replace")
        if line or limit:
            lines = text.splitlines(keepends=True)
            start = max((line or 1) - 1, 0)
            text = "".join(lines[start:start + limit] if limit else lines[start:])
        return ReadTextFileResponse(content=text)

    async def write_text_file(self, session_id, path, content, **kwargs):
        p = self._inside(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        self._log("write_file", {"path": str(p.relative_to(self.workspace)), "bytes": len(content)})
        return WriteTextFileResponse()

    async def create_terminal(self, *a, **k):
        raise RequestError.method_not_found("terminal/create")

    async def terminal_output(self, *a, **k):
        raise RequestError.method_not_found("terminal/output")

    async def release_terminal(self, *a, **k):
        raise RequestError.method_not_found("terminal/release")

    async def wait_for_terminal_exit(self, *a, **k):
        raise RequestError.method_not_found("terminal/wait_for_exit")

    async def kill_terminal(self, *a, **k):
        raise RequestError.method_not_found("terminal/kill")

    async def ext_method(self, method, params):
        self._log("ext_method", {"method": method})
        return {}

    async def ext_notification(self, method, params):
        self._log("ext_notification", {"method": method})

    def on_connect(self, conn) -> None:
        pass


def _image_blocks(images: list[Path]) -> list:
    blocks = []
    for img in images:
        mime = mimetypes.guess_type(str(img))[0] or "image/png"
        blocks.append(image_block(base64.b64encode(Path(img).read_bytes()).decode(), mime, uri=Path(img).resolve().as_uri()))
    return blocks


def _options(resp) -> dict[str, dict]:
    out = {}
    for opt in getattr(resp, "config_options", None) or []:
        d = opt.model_dump(mode="json", by_alias=False) if hasattr(opt, "model_dump") else dict(opt)
        root = d.get("root", d)
        out[root.get("id")] = root
    return out


def _values(opt: dict) -> list[str]:
    vals = []
    for o in opt.get("options") or []:
        if "value" in o:
            vals.append(o["value"])
        for sub in o.get("options") or []:
            vals.append(sub.get("value"))
    return [v for v in vals if v]


# Errors that mean "the hosted service is unreachable right now", not "the task failed".
TRANSIENT = ("503", "502", "504", "websocket", "connection refused", "connection reset", "temporarily unavailable",
             "close code 1012", "close code 1001", "socket closed before",
             # 2026-10-30 22:37-23:18 IST: the hosted service failed turns before any model ran (copper-pilot log:
             # model=None, 0 tokens, HTTP 503 and dropped sockets in between) and surfaced only this generic text.
             # copper-pilot retries 4 times within seconds; an outage needs minutes, not a spent fix round.
             "copperpilot ran into an error", "hosted turn failed", "sent no further detail",
             # 2026-11-02 ~09:10 UTC: a DNS outage failed every agent turn at once with "[Errno -2] Name or service
             # not known" (0 tool calls); not being listed, each one spent a fix attempt or a review batch.
             "name or service not known", "temporary failure in name resolution", "errno -2", "errno -3",
             "network is unreachable", "no route to host", "cannot connect to host",
             # 2026-11-11: the CopperPilot Test server dropped sockets for hours (keepalive ping timeout, HTTP 503).
             "close code 1011", "keepalive ping timeout", "internal server error", "bad gateway")
# Total wait about 56 minutes: a server blip clears in seconds, a deploy or overload in tens of minutes. The turn's own
# deadline still bounds the whole thing.
TRANSIENT_BACKOFF_S = (30, 60, 120, 240, 480, 600, 600, 600, 600)
# copper-pilot retries a dropped socket 9 times itself; when those run out it ends the turn *normally* (stop reason
# max_turn_requests, no error) with this text, asking the user to send "continue". 53 turns across 28 agent logs
# ended this way before v140 and were taken as finished, each spending a fix round on half-done work.
STOPPED_EARLY = "the turn stopped before it finished"


# v164 (Builder pv7z9anybsvc, 24 Nov): a usage-limit refusal carried `"resetAt": "...T06:49:51.503000+00:00"` and the
# bare substring "503" in the error's JSON took it for an HTTP 503. The turn then waited out the usage window 10 minutes
# at a time as an "outage" (not counted against its cap, never returned), so the build recorded no `usage_limit` and
# Builder showed it running for 6 hours with nothing changing. Status codes now match only as whole numbers, not digits
# inside a timestamp or a longer number.
_STATUS_CODE = re.compile(r"(?<![\d.:])50[234](?![\d])")
_TRANSIENT_WORDS = tuple(k for k in TRANSIENT if not k.isdigit())
# What copper-pilot (and the hosted service) say when a turn is refused for the plan's usage, not for an outage.
USAGE_LIMIT_CODE = -32003
USAGE_LIMIT_MARKERS = ("usage limit reached", "reached the current usage window", "weekly usage limit",
                       "usage limit resets", "reached your weekly usage", '"class": "usage_limit"')


def is_transient(text: str) -> bool:
    """The text reports the hosted service as unreachable (an outage), not a refusal or a failed task."""
    t = (text or "").lower()
    if is_usage_limit(t):
        return False
    return bool(_STATUS_CODE.search(t)) or any(k in t for k in _TRANSIENT_WORDS)


def is_usage_limit(text: str) -> bool:
    t = (text or "").lower()
    return any(m in t for m in USAGE_LIMIT_MARKERS)


def usage_limited(exc: BaseException, msg: str = "") -> bool:
    """A turn refused because the account's usage window or weekly balance is used up. It is not retried: the build
    records `usage_limit`, and Builder pauses it until the reset (and resumes it then)."""
    data = getattr(exc, "data", None)
    if isinstance(data, dict) and str(data.get("class") or "").lower() == "usage_limit":
        return True
    if getattr(exc, "code", None) == USAGE_LIMIT_CODE:
        return True
    return is_usage_limit(f"{exc} {msg}")


def stopped_by_outage(text: str) -> bool:
    """The agent's own message says the service dropped the turn (not that the task is done or failed)."""
    tail = (text or "")[-1500:].lower()
    return STOPPED_EARLY in tail and is_transient(tail)


# v142 (owner, 11 Nov): a turn cut by an outage is resumed, never abandoned, for as long as the service is down; the
# wait does not count against the turn's time cap. Backoff grows to a 10-minute cap and then stays there.
OUTAGE_BACKOFF_S = (30, 60, 120, 300, 600)
# copper-pilot-cli (PR #52) marks an unfinished turn in the prompt response's _meta; "/resume" continues it from the
# turn journal on this device (completed tools are not run again). Older CLIs only say so in the text.
RESUME_PROMPT = "/resume"
# Thought lines the CLI sends while it retries a dropped turn by itself: that time is an outage, not work.
OUTAGE_THOUGHT = re.compile(r"^(Retrying \(|Attempt \d+/\d+ failed|Restarting attempt|Waiting for CopperPilot to come "
                            r"back online|Resuming the turn|CopperPilot is (moving|under high demand))", re.I)


def outage_wait(n: int) -> float:
    """Seconds to wait before the n-th (1-based) resume of an outage."""
    return float(OUTAGE_BACKOFF_S[min(max(n, 1), len(OUTAGE_BACKOFF_S)) - 1])


def billed_usage(resp) -> tuple[int, int, int] | None:
    """CopperPilot tokens billed for one prompt, ``(input, output, reports)``, from the CLI's ``_meta.copperpilot.usage``
    (copper-pilot-cli PR "billed usage in prompt meta"); ``None`` from an older CLI or another agent."""
    meta = getattr(resp, "field_meta", None) or {}
    mark = meta.get("copperpilot") if isinstance(meta, dict) else None
    usage = mark.get("usage") if isinstance(mark, dict) else None
    if not isinstance(usage, dict) or usage.get("unit") != "copperpilot_tokens":
        return None
    vals = [usage.get(k) for k in ("inputTokens", "outputTokens", "reports")]
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in vals[:2]):
        return None
    return vals[0], vals[1], vals[2] if isinstance(vals[2], int) and not isinstance(vals[2], bool) else 1


def unfinished_marker(resp) -> dict | None:
    """The CLI's machine-readable unfinished-turn marker (``_meta.copperpilot``), if the response carries one."""
    meta = getattr(resp, "field_meta", None) or {}
    mark = meta.get("copperpilot") if isinstance(meta, dict) else None
    return mark if isinstance(mark, dict) and mark.get("unfinishedTurn") else None
# The agent process or its pipe is gone (not a failed task): restart the process and resend.
DEAD_AGENT_ERRORS = (ConnectionError, BrokenPipeError, EOFError, asyncio.IncompleteReadError)


class AgentSession:
    """``async with AgentSession(...) as s: await s.prompt(text, images)`` - one process, one session."""

    def __init__(self, agent: str | AgentSpec, workspace: str | Path, log_path: str | Path, *,
                 effort: str = "auto", label: str = "", echo: bool = False, mcp_servers: list | None = None,
                 idle_timeout_s: float = 1800):
        self.spec = agent if isinstance(agent, AgentSpec) else resolve_agent(agent)
        self.workspace = Path(workspace).resolve()
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.effort_pref = effort
        self.label = label or self.spec.name
        self.echo = echo
        self.mcp_servers = mcp_servers or []
        self.idle_timeout_s = idle_timeout_s
        self.exhausted = False
        self.recorder = _Recorder(self.workspace, self.log_path, self.label, echo=echo)
        self.session_id: str | None = None
        self.effort: str | None = None
        self.turns = 0
        self._cm = None
        self._conn = None

    async def __aenter__(self) -> AgentSession:
        last: Exception | None = None
        for attempt in range(3):
            try:
                await _bounded(self._start(), HANDSHAKE_S, "handshake")
                return self
            except Exception as exc:  # noqa: BLE001 - retried; the last error is raised
                last = exc
                self.recorder._log("handshake_retry", {"attempt": attempt + 1, "error": f"{type(exc).__name__}: {exc}"})
                await self.__aexit__(None, None, None)
                self._cm = None
                await asyncio.sleep(3.0 * (attempt + 1))
        raise last  # type: ignore[misc]

    async def _start(self) -> None:
        env = {**os.environ, **self.spec.env}
        # Never leave stderr on an unread pipe: a chatty agent would block once the pipe fills.
        self._stderr = open(self.log_path.with_suffix(".stderr.log"), "ab")
        self._cm = spawn_agent_process(self.recorder, *memory_capped(self.spec.command), cwd=str(self.workspace), env=env,
                                       transport_kwargs={"limit": STDIO_LIMIT, "stderr": self._stderr.fileno()})
        self._conn, self._proc = await self._cm.__aenter__()
        init = await self._conn.initialize(
            protocol_version=PROTOCOL_VERSION,
            client_capabilities=ClientCapabilities(fs=FileSystemCapabilities(read_text_file=True, write_text_file=True),
                                                   terminal=False),
            client_info=Implementation(name="rea-hardware", title="REA Hardware", version="0.1.0"),
        )
        self.recorder._log("initialize", init.model_dump(mode="json", by_alias=False, exclude_none=True))
        reload_id = getattr(self, "_reload_id", None)
        caps = getattr(init, "agent_capabilities", None)
        if reload_id and getattr(caps, "load_session", False):
            # The previous agent process died mid-turn: load its session into this one, so the turn journal and the
            # conversation carry over (v142). Its history is replayed as updates; keep that out of this turn's text.
            self.recorder.replaying = True
            try:
                loaded = await self._conn.load_session(cwd=str(self.workspace), mcp_servers=self.mcp_servers,
                                                       session_id=reload_id)
                self.session_id = reload_id
                self.recorder._log("session_reloaded", {"id": reload_id})
                await self._configure(_options(loaded))
                return
            except Exception as exc:  # noqa: BLE001 - fall back to a new session
                self.recorder._log("session_reload_failed", {"id": reload_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
            finally:
                self.recorder.replaying = False
        try:
            resp = await self._conn.new_session(cwd=str(self.workspace), mcp_servers=self.mcp_servers)
        except RequestError as exc:
            if "auth" not in str(exc).lower():
                raise
            # Try each advertised non-interactive auth method (API keys from the environment, cached logins).
            methods = [m for m in (getattr(init, "auth_methods", None) or [])
                       if "terminal" not in str(getattr(m, "type", "") or "").lower()]
            for m in methods:
                try:
                    await self._conn.authenticate(method_id=m.id)
                    break
                except RequestError:
                    continue
            else:
                raise RequestError.invalid_request({"details": (
                    f"{self.spec.name} needs a login: run its CLI login once (e.g. `{self.spec.command[-1]}` docs) "
                    f"or set its API key env var. Advertised methods: {[getattr(m, 'id', '?') for m in getattr(init, 'auth_methods', None) or []]}")}) from exc
            resp = await self._conn.new_session(cwd=str(self.workspace), mcp_servers=self.mcp_servers)
        self.session_id = resp.session_id
        opts = _options(resp)
        self.recorder._log("session", {"id": self.session_id, "options": list(opts)})
        await self._configure(opts)

    async def _configure(self, opts: dict[str, dict]) -> None:
        sp = self.spec
        if sp.mode_option and sp.mode_value and sp.mode_option in opts and sp.mode_value in _values(opts[sp.mode_option]):
            await self._conn.set_config_option(config_id=sp.mode_option, session_id=self.session_id, value=sp.mode_value)
        elif sp.mode_value:
            try:
                await self._conn.set_session_mode(session_id=self.session_id, mode_id=sp.mode_value)
            except Exception:  # noqa: BLE001 - optional
                pass
        if sp.effort_option and sp.effort_option in opts:
            wanted = sp.effort_values if self.effort_pref == "auto" else [self.effort_pref]
            known = effort.intelligence_unavailable(self.workspace)
            if known and effort.INTELLIGENCE in wanted and len(wanted) > 1:
                # v162: an earlier turn or review in this workspace was refused Intelligence for the plan; start at
                # the next level instead of being refused again (each session used to pay one refused call)
                wanted = [v for v in wanted if v != effort.INTELLIGENCE]
                self.recorder._log("effort_skipped", {"effort": effort.INTELLIGENCE, "reason": known})
            available = _values(opts[sp.effort_option])
            for value in wanted:
                if value in available:
                    try:
                        await self._conn.set_config_option(config_id=sp.effort_option, session_id=self.session_id, value=value)
                        self.effort = value
                        break
                    except Exception as exc:  # noqa: BLE001
                        self.recorder._log("effort_rejected", {"value": value, "error": str(exc)})
        self.recorder._log("configured", {"effort": self.effort})

    async def _downgrade_effort(self, reason: str = "") -> bool:
        """Intelligence needs a paid plan; fall back to the next effort level the agent offers, and record for the
        workspace that the plan refused it (v162), so later sessions and design reviews start there."""
        sp = self.spec
        if not sp.effort_option or self.effort is None:
            return False
        order = sp.effort_values
        if self.effort not in order or order.index(self.effort) + 1 >= len(order):
            return False
        nxt = order[order.index(self.effort) + 1]
        await self._conn.set_config_option(config_id=sp.effort_option, session_id=self.session_id, value=nxt)
        self.recorder._log("effort_fallback", {"from": self.effort, "to": nxt})
        if self.effort == effort.INTELLIGENCE:
            effort.mark_unavailable(self.workspace, effort.refusal_line(reason) or reason[:300])
        self.effort = nxt
        return True

    async def prompt(self, text: str, images: list[Path] | None = None, timeout_s: float | None = None) -> TaskResult:
        t0 = time.monotonic()
        self.recorder.message_parts.clear()
        tools0, tokens0 = self.recorder.tool_calls, self.recorder.tokens
        if images and not self.spec.images:
            rels = []
            for i in images:
                try:
                    rels.append(str(Path(i).resolve().relative_to(self.workspace)))
                except ValueError:
                    rels.append(str(i))
            text = text + "\n\nReference images (open them with your file tools): " + ", ".join(rels)
        blocks = [text_block(text)] + (_image_blocks(images or []) if self.spec.images else [])
        self.recorder._log("prompt", {"text": text[:4000], "images": [str(i) for i in images or []]})
        result = TaskResult(agent=self.spec.name, session_id=self.session_id, log=str(self.log_path))
        attempts = outages = 0
        paused = 0.0  # our own waits for the service to come back
        out0 = self.recorder.outage_seconds()

        def worked() -> float:
            # Outage time (ours and the agent's own retries) does not count against the turn's cap (owner, 11 Nov).
            return time.monotonic() - t0 - paused - (self.recorder.outage_seconds() - out0)

        async def wait_out(seconds: float) -> None:
            nonlocal paused
            t = time.monotonic()
            await asyncio.sleep(seconds)
            paused += time.monotonic() - t

        while True:
            attempts += 1
            # One deadline for the whole turn: each transient retry used to get the full timeout again (laptop i12's
            # usb_left: a 90-minute turn ran 10,752 s across retries).
            left = None if timeout_s is None else timeout_s - worked()
            if left is not None and left <= 0:
                result.error, result.stop_reason = "timeout", "timeout"
                break
            mark = len(self.recorder.message_parts)
            task = asyncio.create_task(self._conn.prompt(session_id=self.session_id, prompt=blocks))
            try:
                resp = await self._watch(task, left)
                result.stop_reason = str(resp.stop_reason)
                billed = billed_usage(resp)
                if billed is not None:  # every prompt is billed, the resumes of an outage too
                    result.billed_input_tokens += billed[0]
                    result.billed_output_tokens += billed[1]
                    result.billed_reports += billed[2]
                marker = unfinished_marker(resp)
                if marker or stopped_by_outage("".join(self.recorder.message_parts[mark:])):
                    # The turn ended only because the service kept dropping it. Resume it from its journal on the same
                    # session for as long as the outage lasts (v142; v140 gave up after nine tries).
                    outages += 1
                    wait = outage_wait(outages)
                    self.recorder._log("outage_resume", {"n": outages, "wait_s": wait, "stop_reason": result.stop_reason,
                                                         "marker": marker or None})
                    await wait_out(wait)
                    blocks = [text_block(str((marker or {}).get("resumeWith") or RESUME_PROMPT))]
                    continue
                break
            except RequestError as exc:
                msg = json.dumps(getattr(exc, "data", None) or str(exc))
                # Only the plan's refusal of Intelligence moves the session down. A usage limit is not one: before
                # v162 the match on "plan" / "402" / "usage_limit" put a paid account on Balanced for the rest of the
                # session after its usage window ran out (and only on a turn's first attempt).
                refused = str(exc) if effort.plan_refused(str(exc)) else msg if effort.plan_refused(msg) else ""
                if refused and await self._downgrade_effort(refused):
                    continue
                if usage_limited(exc, msg):
                    # Not an outage: waiting it out here hid the limit from the build and from Builder (v164).
                    self.recorder._log("usage_limit", {"error": msg[:300]})
                    result.error = f"{exc} {msg[:500]}"
                    result.stop_reason = "error"
                    break
                if is_transient(msg):
                    # The hosted service is unreachable (503, refused WebSocket): wait and resend, for as long as it
                    # stays down, instead of failing the turn and spending a fix round on an outage. The prompt may
                    # never have reached the service, so it is sent again in full; the work so far is on disk.
                    outages += 1
                    wait = outage_wait(outages)
                    self.recorder._log("transient_retry", {"n": outages, "wait_s": wait, "error": msg[:300]})
                    await wait_out(wait)
                    blocks = [text_block("The connection to the service dropped; continue the task below from where "
                                         "the files on disk leave it.\n\n" + text)] + blocks[1:]
                    continue
                result.error = f"{exc} {msg[:500]}"
                result.stop_reason = "error"
                if "too large" in msg.lower() or "context" in msg.lower() and "exceed" in msg.lower():
                    self.exhausted = True  # this conversation cannot take another turn: callers must start a new one
                break
            except asyncio.TimeoutError:
                task.cancel()
                await self.cancel()
                result.error = "timeout"
                result.stop_reason = "timeout"
                break
            except DEAD_AGENT_ERRORS as exc:
                # The agent process went away mid-conversation ("Connection closed"): retro i7's judge revision died
                # on its first prompt at 01:30 on 3 Nov and the exception ended the whole build. Start a fresh agent
                # process, reload this session into it (its turn journal survives on disk) and resume the turn.
                if attempts > len(TRANSIENT_BACKOFF_S):
                    result.error, result.stop_reason = f"agent process lost: {type(exc).__name__}: {exc}", "error"
                    break
                wait = TRANSIENT_BACKOFF_S[attempts - 1]
                old = self.session_id
                self.recorder._log("agent_restart", {"attempt": attempts, "wait_s": wait, "session": old,
                                                     "error": f"{type(exc).__name__}: {exc}"[:300]})
                await self.__aexit__(None, None, None)
                await wait_out(wait)
                self._reload_id = old
                try:
                    await self.__aenter__()
                except Exception as exc2:  # noqa: BLE001 - counted as another attempt
                    self.recorder._log("agent_restart_failed", {"error": f"{type(exc2).__name__}: {exc2}"[:300]})
                    continue
                finally:
                    self._reload_id = None
                result.session_id = self.session_id
                if self.session_id == old:
                    blocks = [text_block(RESUME_PROMPT)]
                else:
                    blocks = [text_block("The agent process restarted; continue the task below from where the files "
                                         "on disk leave it.\n\n" + text)] + blocks[1:]
                continue
        self.turns += 1
        result.text = "".join(self.recorder.message_parts)
        result.seconds = round(time.monotonic() - t0, 1)
        result.tool_calls = self.recorder.tool_calls - tools0
        result.tokens = self.recorder.tokens - tokens0
        result.effort = self.effort
        result.turns = self.turns
        self.recorder._log("prompt_done", {k: v for k, v in result.__dict__.items() if k != "text"})
        return result

    async def _watch(self, task: asyncio.Task, timeout_s: float | None):
        start = time.monotonic()
        out0 = self.recorder.outage_seconds(start)
        while True:
            done, _ = await asyncio.wait({task}, timeout=min(15.0, timeout_s or DEFAULT_TURN_S))
            if done:
                return task.result()
            now = time.monotonic()
            limit = timeout_s or DEFAULT_TURN_S
            # time the agent spends riding out an outage by itself is not working time (v142)
            if now - start - (self.recorder.outage_seconds(now) - out0) > limit:
                raise asyncio.TimeoutError
            if now - self.recorder.last_activity > self.idle_timeout_s:
                raise asyncio.TimeoutError

    async def cancel(self) -> None:
        """Ask the agent to stop, but never wait on it for long: desktop i17's integration turn passed its 90-min cap
        and ran on (2 h+) because the cancel request itself did not return while the hosted turn kept working."""
        if self._conn and self.session_id:
            try:
                await asyncio.wait_for(self._conn.cancel(session_id=self.session_id), timeout=CANCEL_WAIT_S)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                self.recorder._log("cancel_unanswered", {"after_s": CANCEL_WAIT_S})

    async def __aexit__(self, *exc) -> None:
        """Close the connection, then make sure the agent process is gone.

        Idempotent: the pipeline closes a replaced session early (v102) and its exit stack closes it again at the end.
        VR glasses i1 (11 Nov): acp's close waits for its handler tasks and one never finished, so
        ``wait_for(close, 20)`` never returned (it waits for the cancelled close too). Two boards hung for 3.5 h and
        about 30 replaced agent processes stayed alive. The close now runs as its own task that is never awaited
        past CLOSE_WAIT_S, and a process still alive after it is killed."""
        cm, self._cm = self._cm, None
        if cm is not None:
            task = asyncio.ensure_future(cm.__aexit__(*exc))
            done, _ = await asyncio.wait({task}, timeout=CLOSE_WAIT_S)
            if done:
                if not task.cancelled():
                    task.exception()  # retrieved, so a failed close is not reported as unhandled
            else:
                task.cancel()  # not awaited: a close that ignores its cancel must not hang the build
                self.recorder._log("close_unanswered", {"after_s": CLOSE_WAIT_S})
        proc = getattr(self, "_proc", None)
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        if getattr(self, "_stderr", None):
            self._stderr.close()
            self._stderr = None


async def run_task(agent: str, workspace: str | Path, prompt: str, *, images: list[Path] | None = None,
                   log_path: str | Path, effort: str = "auto", timeout_s: float | None = None,
                   echo: bool = False, label: str = "") -> TaskResult:
    try:
        async with AgentSession(agent, workspace, log_path, effort=effort, echo=echo, label=label) as s:
            return await s.prompt(prompt, images=images, timeout_s=timeout_s)
    except Exception as exc:  # noqa: BLE001 - surface spawn/handshake failures as results
        return TaskResult(agent=str(agent), stop_reason="error", error=f"{type(exc).__name__}: {exc}", log=str(log_path))

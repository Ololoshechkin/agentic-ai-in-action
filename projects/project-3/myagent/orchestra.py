"""Other coding agents as subprocesses, driven over ACP.

Everywhere else in this project we are the ACP *agent*. Here we are also the
ACP *client*: we spawn Claude Code, Codex, Gemini CLI or a second copy of
ourselves exactly the way the IDE spawns us, forward their progress to the IDE
and broker their permission requests into the IDE's own dialog.

The orchestrator owns the policy: which agent, which task, how long, what
happens on cancel. The protocol is the same in both directions.

Everything a child writes to its stderr is relayed into our log, one line at a
time and tagged ``[<agent id>]`` - so one log tells the story of the whole
workflow, and a talkative child can never fill its pipe and stall.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from acp import PROTOCOL_VERSION, Client, spawn_agent_process
from acp.schema import ClientCapabilities, Implementation, RequestPermissionResponse, TextContentBlock, ToolCallUpdate

from . import AGENT_NAME, __version__

log = logging.getLogger(__name__)

STAGE_TIMEOUT = float(os.environ.get("MYAGENT_DELEGATE_TIMEOUT", "1200"))  # seconds per delegated task


@dataclass(frozen=True)
class AgentSpec:
    id: str
    title: str
    command: tuple[str, ...]


# Built-in delegates. Override any command with MYAGENT_AGENT_<ID>="cmd args…".
DEFAULTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "claude": ("Claude Code", ("npx", "-y", "@agentclientprotocol/claude-agent-acp")),
    "codex": ("Codex", ("npx", "-y", "@agentclientprotocol/codex-acp")),
    "gemini": ("Gemini CLI", ("gemini", "--acp")),
    "self": ("My Agent", (sys.executable, "-m", "myagent")),
}

# The npm adapters, as installed binaries: on PATH, or in the cache where IntelliJ IDEA keeps the agents it
# downloaded (<cache>/acp-agents/<ide id>/<version>/node_modules/.bin/<binary>). Starting those takes a second;
# `npx -y` re-resolves the package against the registry first, which on a slow network takes minutes.
ADAPTERS: dict[str, tuple[str, str]] = {"claude": ("claude-agent-acp", "claude-acp"), "codex": ("codex-acp", "codex-acp")}
IDE_CACHES = ("Library/Caches/JetBrains", ".cache/JetBrains")


def installed_adapter(agent_id: str) -> tuple[str, ...] | None:
    """The adapter binary this machine already has, newest IDE-cached version if several; ``None`` → use npx."""
    if agent_id not in ADAPTERS:
        return None
    binary, ide_id = ADAPTERS[agent_id]
    on_path = shutil.which(binary)
    if on_path:
        return (on_path,)
    cached = [p for cache in IDE_CACHES for p in Path.home().glob(f"{cache}/*/acp-agents/{ide_id}/*/node_modules/.bin/{binary}")]
    if not cached:
        return None
    newest = max(cached, key=lambda p: [int(x) if x.isdigit() else -1 for x in p.parts[-4].split(".")])
    return (str(newest),)


def specs() -> dict[str, AgentSpec]:
    out: dict[str, AgentSpec] = {}
    for agent_id, (title, command) in DEFAULTS.items():
        override = os.environ.get(f"MYAGENT_AGENT_{agent_id.upper()}")
        if override:
            command = tuple(shlex.split(override))
        else:
            command = installed_adapter(agent_id) or command
        out[agent_id] = AgentSpec(agent_id, title, command)
    return out


class Bridge(Protocol):
    """How a delegate reaches the user: implemented by the agent, which owns the IDE connection."""

    async def announce(self, spec: AgentSpec, task: str) -> str:
        """Tell the IDE a child started; return the id the IDE knows the child by."""

    async def forward(self, child_id: str, update: Any) -> None:
        """Pass one of the child's session updates on to the IDE."""

    async def permission(self, child_id: str, spec: AgentSpec, tool_call: ToolCallUpdate, options: list) -> RequestPermissionResponse:
        """Decide a child's permission request - usually by asking the user."""

    async def finished(self, child_id: str, stop_reason: str) -> None:
        """Tell the IDE the child is done."""


@dataclass
class DelegateResult:
    agent: str
    text: str  # what the child said
    stop_reason: str  # end_turn · cancelled · refusal · max_tokens · timeout · error: …
    seconds: float = 0.0  # wall time from spawn to answer
    info: str = ""  # how the child introduced itself in initialize, e.g. "codex-acp 2.13.0"

    @property
    def ok(self) -> bool:
        return self.stop_reason == "end_turn"


class _ChildClient(Client):
    """What the child agent sees as its client: us."""

    def __init__(self, bridge: Bridge, spec: AgentSpec) -> None:
        self.bridge = bridge
        self.spec = spec
        self.child_id: str | None = None
        self.text: list[str] = []

    async def session_update(self, session_id: str, update: Any, **_: Any) -> None:
        if update.session_update == "agent_message_chunk" and getattr(update.content, "type", None) == "text":
            self.text.append(update.content.text)
        if self.child_id:
            await self.bridge.forward(self.child_id, update)

    async def request_permission(self, session_id: str, tool_call: ToolCallUpdate, options: list, **_: Any) -> RequestPermissionResponse:
        return await self.bridge.permission(self.child_id or "", self.spec, tool_call, options)

    async def auth_status_update(self, **_: Any) -> None:
        pass  # Claude Code and Codex adapters announce their login state; nothing to do for us


async def run_delegate(spec: AgentSpec, task: str, cwd: str, mcp_servers: list, bridge: Bridge, timeout: float = STAGE_TIMEOUT) -> DelegateResult:
    """Spawn the agent, do the handshake, send one task, stream everything to the IDE, return its answer."""
    client = _ChildClient(bridge, spec)
    stop, info = "error: not started", ""
    started = time.monotonic()
    log.info("%s: starting `%s` in %s", spec.id, " ".join(spec.command), cwd)
    try:
        async with spawn_agent_process(client, *spec.command, cwd=cwd, env=dict(os.environ), use_unstable_protocol=True) as (conn, proc):
            relay = asyncio.create_task(_relay_stderr(spec.id, proc.stderr))
            try:
                init = await conn.initialize(
                    protocol_version=PROTOCOL_VERSION,
                    client_capabilities=ClientCapabilities(),  # we offer no file system or terminal: children bring their own tools
                    client_info=Implementation(name=AGENT_NAME, title="My Agent (orchestrator)", version=__version__),
                )
                info = " ".join(filter(None, (init.agent_info.name, init.agent_info.version))) if init.agent_info else ""
                log.info("%s: connected to %s (pid %s, protocol %s)", spec.id, info or "an agent without agent_info", proc.pid, init.protocol_version)
                session = await conn.new_session(cwd=cwd, mcp_servers=mcp_servers)  # the IDE's MCP servers go to the child too
                log.info("%s: session %s, sending the task (%d chars)", spec.id, session.session_id, len(task))
                client.child_id = await bridge.announce(spec, task)
                try:
                    response = await asyncio.wait_for(
                        conn.prompt(session_id=session.session_id, prompt=[TextContentBlock(text=task)]), timeout
                    )
                    stop = response.stop_reason
                except asyncio.TimeoutError:
                    stop = "timeout"
                    log.warning("%s: no answer after %.0fs, cancelling it", spec.id, timeout)
                    await _quietly(conn.cancel(session_id=session.session_id))
                except asyncio.CancelledError:  # the user cancelled us: tell the child, then propagate
                    stop = "cancelled"
                    log.info("%s: cancelled by the user, forwarding session/cancel", spec.id)
                    await _quietly(conn.cancel(session_id=session.session_id))
                    raise
                finally:
                    if client.child_id:
                        await _quietly(bridge.finished(client.child_id, stop))
            finally:
                if proc.returncode is None:
                    proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), 5)
                    except asyncio.TimeoutError:
                        proc.kill()
                await _quietly(relay, 2)  # flush the child's last log lines
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - a broken delegate must not take the orchestrator down
        log.warning("%s: failed: %s", spec.id, e)
        stop = f"error: {type(e).__name__}: {e}"
    seconds = time.monotonic() - started
    text = "".join(client.text).strip()
    log.info("%s: finished with %s after %.1fs (%d chars of text)", spec.id, stop, seconds, len(text))
    return DelegateResult(spec.id, text, stop, seconds, info)


async def _relay_stderr(agent_id: str, stream: asyncio.StreamReader | None) -> None:
    """The child's stderr, line by line, into our log - tagged with the agent, trimmed to a sane width."""
    if stream is None:
        return
    while True:
        try:
            raw = await stream.readline()
        except (asyncio.LimitOverrunError, ValueError):  # a line longer than the stream buffer
            raw = await stream.read(65536)
        if not raw:
            return
        line = raw.decode("utf-8", "replace").rstrip()
        if line:
            log.info("[%s] %s", agent_id, line[:400])


async def _quietly(coro, timeout: float = 3.0) -> None:
    try:
        await asyncio.wait_for(coro, timeout)
    except Exception:  # noqa: BLE001
        pass

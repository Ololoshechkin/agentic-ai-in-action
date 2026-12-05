#!/usr/bin/env python
"""Drive an ACP agent from a terminal the way IntelliJ IDEA does - a rehearsal harness.

    .venv/bin/python demo/drive.py --cwd ~/tmp/acp-gitex-project-3 "/agents"
    .venv/bin/python demo/drive.py --cwd ~/tmp/acp-gitex-project-3 --mode build "@demo/task.txt"

The agent's command and environment come from an entry of ``~/.jetbrains/acp.json``
(``--agent``, default "Gitex MultiAgent"), exactly as the IDE would launch it. The
process gets a clean environment - PATH, HOME, a few locale variables and the
entry's ``env`` block, nothing else from this shell - so a green run proves the
acp.json entry works on its own. Like the IDE, the harness advertises subagent
support, so child agents arrive as their own sessions. Every ``session/update``
is printed as it arrives, permission requests are answered with ``--decision``,
and the agent's stderr (its log, including the relayed logs of its children) is
shown indented and written, together with the trace, to ``--log``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any

from acp import PROTOCOL_VERSION, Client, spawn_agent_process
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    DeniedOutcome,
    Implementation,
    RequestPermissionResponse,
    SubagentCapabilities,
    TextContentBlock,
)

SAFE_ENV = ("HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")
STANDARD_PATH = ("/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
TOOLS_ON_PATH = ("node", "npx", "uv", "git")  # whatever this shell can find, the agent can find too


def load_entry(config: Path, name: str) -> dict[str, Any]:
    servers = json.loads(config.read_text(encoding="utf-8")).get("agent_servers") or {}
    if name not in servers:
        sys.exit(f"No agent named {name!r} in {config}; known: {', '.join(servers) or 'none'}")
    return servers[name]


def clean_env(entry_env: dict[str, str], extra_path: list[str]) -> dict[str, str]:
    """PATH + HOME + locale + the acp.json env - no API keys, proxies or Claude Code variables from this shell."""
    env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
    found = [str(Path(p).parent) for p in (shutil.which(t) for t in TOOLS_ON_PATH) if p]
    env["PATH"] = os.pathsep.join(dict.fromkeys([*extra_path, *found, *STANDARD_PATH, str(Path.home() / ".local/bin")]))
    env.update(entry_env)
    return env


class Trace:
    """Console + log file, with elapsed time; streamed chat text stays on one line until something else happens."""

    def __init__(self, path: Path | None) -> None:
        self.t0 = time.monotonic()
        self.file = path.open("a", encoding="utf-8") if path else None
        self.open_tag: str | None = None
        self.at_line_start = True

    def stamp(self) -> str:
        s = time.monotonic() - self.t0
        return f"+{int(s // 60):02d}:{s % 60:04.1f}"

    def _emit(self, text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()
        if self.file:
            self.file.write(text)
            self.file.flush()

    def _break(self) -> None:
        if not self.at_line_start:
            self._emit("\n")
        self.open_tag, self.at_line_start = None, True

    def chunk(self, tag: str, text: str) -> None:
        if self.open_tag != tag:
            if not text.strip():
                return
            self._break()
            self._emit(f"{self.stamp()} [{tag}] ")
            self.open_tag = tag
            text = text.lstrip("\n")
        self._emit(text)
        self.at_line_start = text.endswith("\n")

    def line(self, tag: str, text: str) -> None:
        self._break()
        self._emit(f"{self.stamp()} [{tag}] {text}\n")

    def stderr(self, text: str) -> None:
        self._break()
        self._emit(f"{self.stamp()}   │ {text}\n")


class Ide(Client):
    """Prints what the IDE would render and answers what the IDE would ask."""

    def __init__(self, decision: str, trace: Trace) -> None:
        self.decision, self.trace = decision, trace
        self.main: str | None = None
        self.counts: dict[str, int] = {}
        self.children: dict[str, str] = {}
        self.permissions: list[str] = []

    def tag(self, session_id: str) -> str:
        if session_id == self.main:
            return "main"
        return session_id.split(":", 1)[1] if ":" in session_id else session_id[:8]

    async def session_update(self, session_id: str, update: Any, **_: Any) -> None:
        kind = update.session_update
        self.counts[kind] = self.counts.get(kind, 0) + 1
        tag = self.tag(session_id)
        if kind == "agent_message_chunk":
            text = getattr(update.content, "text", None)
            if text:
                self.trace.chunk(tag, text)
        elif kind == "agent_thought_chunk":
            text = (getattr(update.content, "text", None) or "").strip()
            if text:
                self.trace.line(tag, f"(thinking) {' '.join(text.split())[:140]}")
        elif kind == "tool_call":
            where = f" @ {update.locations[0].path}" if update.locations else ""
            self.trace.line(tag, f"⚙ {update.tool_call_id} {update.kind or 'other'} {update.title!r} [{update.status or 'pending'}]{where}")
        elif kind == "tool_call_update":
            detail = str(update.raw_output or "")
            if not detail and update.content:
                first = update.content[0]
                detail = getattr(getattr(first, "content", None), "text", None) or getattr(first, "new_text", None) or ""
            detail = " ".join(str(detail).split())[:140]
            self.trace.line(tag, f"⚙ {update.tool_call_id} → {update.status}{' · ' + detail if detail else ''}")
        elif kind == "plan":
            marks = {"completed": "x", "in_progress": ">", "pending": " "}
            self.trace.line(tag, "☰ plan: " + " · ".join(f"[{marks.get(e.status, '?')}] {e.content}" for e in update.entries))
        elif kind == "subagent_update":
            state = getattr(update.state, "state", None) or "?"
            if update.title:
                self.children[update.session_id] = update.title
            self.trace.line(tag, f"⇢ child session {self.tag(update.session_id)} · {self.children.get(update.session_id, '')} · {state}")
        elif kind == "available_commands_update":
            self.trace.line(tag, "commands: " + ", ".join("/" + c.name for c in update.available_commands))
        elif kind == "current_mode_update":
            self.trace.line(tag, f"mode → {update.current_mode_id}")
        else:
            self.trace.line(tag, f"{kind}: {update.model_dump_json(exclude_none=True)[:200]}")

    async def request_permission(self, session_id: str, tool_call: Any, options: list, **_: Any) -> RequestPermissionResponse:
        family = self.decision.split("_")[0]
        pick = next((o for o in options if o.kind == self.decision), None) or next((o for o in options if o.kind.startswith(family)), None)
        title = tool_call.title or tool_call.tool_call_id
        self.permissions.append(title)
        self.trace.line(self.tag(session_id), f"? permission {title!r} → {pick.name if pick else 'cancelled'}")
        if pick is None:
            return RequestPermissionResponse(outcome=DeniedOutcome())
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id=pick.option_id))

    async def auth_status_update(self, **_: Any) -> None:
        pass


async def relay_stderr(stream: asyncio.StreamReader | None, trace: Trace) -> None:
    if stream is None:
        return
    while True:
        try:
            raw = await stream.readline()
        except (asyncio.LimitOverrunError, ValueError):
            raw = await stream.read(65536)
        if not raw:
            return
        line = raw.decode("utf-8", "replace").rstrip()
        if line:
            trace.stderr(line)


async def run(args: argparse.Namespace) -> int:
    entry = load_entry(Path(args.config).expanduser(), args.agent)
    cwd = Path(args.cwd).expanduser().resolve()
    if not cwd.is_dir():
        sys.exit(f"{cwd} is not a directory (run demo/setup-workspace.sh first?)")
    prompts = [Path(p[1:]).read_text(encoding="utf-8").strip() if p.startswith("@") else p for p in args.prompt]
    log_path = Path(args.log).expanduser() if args.log else cwd / ".myagent" / "drive.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    trace = Trace(log_path)
    env = clean_env(entry.get("env") or {}, args.path)
    for kv in args.env:
        key, _, value = kv.partition("=")
        env[key] = value
    command, cargs = entry["command"], [str(a) for a in entry.get("args") or []]
    caps = ClientCapabilities() if args.no_subagents else ClientCapabilities(subagents=SubagentCapabilities())
    ide = Ide(args.decision, trace)

    trace.line("drive", f"agent {args.agent!r}: {command} {' '.join(cargs)}".rstrip())
    trace.line("drive", f"cwd {cwd} · mode {args.mode} · permissions {args.decision} · subagents {'off' if args.no_subagents else 'on'} · log {log_path}")
    trace.line("drive", "env: " + ", ".join(sorted(env)))
    failures, t_all = 0, time.monotonic()
    async with spawn_agent_process(ide, command, *cargs, env=env, cwd=str(cwd), use_unstable_protocol=True) as (conn, proc):
        relay = asyncio.create_task(relay_stderr(proc.stderr, trace))
        try:
            init = await conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=caps,
                client_info=Implementation(name="drive", title="drive.py (IDE stand-in)", version="0"),
            )
            info = init.agent_info
            trace.line("drive", f"initialized: {info.name if info else '?'} {info.version if info else ''} · protocol {init.protocol_version} · pid {proc.pid}")
            session = await conn.new_session(cwd=str(cwd), mcp_servers=[])
            ide.main = session.session_id
            modes = ", ".join(m.id for m in session.modes.available_modes) if session.modes else "-"
            trace.line("drive", f"session {session.session_id} · modes {modes}")
            if args.mode:
                await conn.set_session_mode(session_id=session.session_id, mode_id=args.mode)

            def on_sigint() -> None:
                trace.line("drive", "Ctrl-C: sending session/cancel (press again to quit)")
                asyncio.ensure_future(conn.cancel(session_id=session.session_id))
                asyncio.get_running_loop().remove_signal_handler(signal.SIGINT)

            asyncio.get_running_loop().add_signal_handler(signal.SIGINT, on_sigint)
            for text in prompts:
                trace.line("drive", f">>> {text if len(text) < 400 else text[:400] + '…'}")
                t0 = time.monotonic()
                try:
                    response = await asyncio.wait_for(conn.prompt(session_id=session.session_id, prompt=[TextContentBlock(text=text)]), args.timeout)
                    stop = response.stop_reason
                except asyncio.TimeoutError:
                    stop = "timeout (harness)"
                    await conn.cancel(session_id=session.session_id)
                trace.line("drive", f"<<< {stop} after {time.monotonic() - t0:.1f}s")
                failures += stop != "end_turn"
        finally:
            counts = ", ".join(f"{k} ×{v}" for k, v in sorted(ide.counts.items()))
            kids = ", ".join(f"{ide.tag(k)} ({v})" for k, v in ide.children.items()) or "none"
            trace.line("drive", f"done after {time.monotonic() - t_all:.1f}s · updates: {counts}")
            trace.line("drive", f"child sessions: {kids} · permission requests: {len(ide.permissions)}")
    try:
        await asyncio.wait_for(relay, 3)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        pass
    return 1 if failures else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prompt", nargs="+", help="prompts to send in order; @file reads one from a file")
    ap.add_argument("--agent", default="Gitex MultiAgent", help="entry in acp.json (default: %(default)s)")
    ap.add_argument("--config", default="~/.jetbrains/acp.json")
    ap.add_argument("--cwd", required=True, help="the workspace the agent works in (what the IDE would have open)")
    ap.add_argument("--mode", default="build", choices=["ask", "build", "brave"])
    ap.add_argument("--decision", default="allow_once", choices=["allow_once", "allow_always", "reject_once"], help="answer to every permission request")
    ap.add_argument("--no-subagents", action="store_true", help="do not advertise subagent support (children are flattened into the chat)")
    ap.add_argument("--timeout", type=float, default=3600, help="seconds per prompt")
    ap.add_argument("--log", help="trace + agent log file (default: <cwd>/.myagent/drive.log)")
    ap.add_argument("--path", action="append", default=[], help="extra PATH directory for the agent (repeatable)")
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="add to / override the entry's env (repeatable), e.g. MYAGENT_AGENT_CODEX=…")
    sys.exit(asyncio.run(run(ap.parse_args())))


if __name__ == "__main__":
    main()

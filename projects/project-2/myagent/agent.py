"""The ACP side of the agent - step 2: IDE tools and skills.

New compared with project-1:

- ``session/new`` mounts the MCP servers the client passes. IntelliJ IDEA passes
  its own server, so the model gets code intelligence and debugger tools.
- Skills in Claude's ``SKILL.md`` format are discovered from user, project and
  IDE directories, advertised as slash commands and loaded on demand - by the
  user (``/ij-debugger …``) or by the model (``load_skill``).

Everything else (streaming, tool-call cards, diffs, permissions, modes,
cancellation) is unchanged from step 1.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from acp import PROTOCOL_VERSION, Agent, RequestError
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AvailableCommand,
    AvailableCommandInput,
    AvailableCommandsUpdate,
    ContentToolCallContent,
    CurrentModeUpdate,
    FileEditToolCallContent,
    Implementation,
    InitializeResponse,
    McpCapabilities,
    NewSessionResponse,
    PermissionOption,
    PromptCapabilities,
    PromptResponse,
    SessionMode,
    SessionModeState,
    SetSessionModeResponse,
    TextContentBlock,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    UnstructuredCommandInput,
)

from . import AGENT_NAME, AGENT_TITLE, __version__
from .llm import Chat, ToolCall, ToolResult, ToolSpec, make_chat
from .mcp_tools import McpMount, McpTool, mount_all
from .prompts import NO_MODEL_MESSAGE, system_prompt
from .skills import Skill, body as skill_body, catalog, discover
from .tools import NEEDS_PERMISSION, TOOL_KIND, TOOL_SPECS, ToolOutput, Workspace, describe, run_tool

log = logging.getLogger(__name__)

MAX_STEPS = 60  # model calls per prompt turn

MODES = [
    SessionMode(id="ask", name="Ask", description="Read-only: no edits, no commands"),
    SessionMode(id="build", name="Build", description="Edits and commands ask for permission"),
    SessionMode(id="brave", name="Brave", description="Full autonomy: no questions asked"),
]
DEFAULT_MODE = "build"

LOAD_SKILL = ToolSpec(
    "load_skill",
    "Load the full instructions of a skill by name. Use it as soon as a task matches a skill's description.",
    {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False},
)


@dataclass
class Session:
    id: str
    cwd: str
    chat: Chat | None
    workspace: Workspace
    extra_roots: list[str]
    mounts: list[McpMount]
    mcp_tools: dict[str, McpTool]
    skills: dict[str, Skill]
    mode: str = DEFAULT_MODE
    always_allowed: set[str] = field(default_factory=set)
    task: asyncio.Task | None = None

    @property
    def tool_specs(self) -> list[ToolSpec]:
        return [*TOOL_SPECS, LOAD_SKILL, *(t.spec for t in self.mcp_tools.values())]


class MyAgent(Agent):
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}

    # -- connection -----------------------------------------------------------

    def on_connect(self, conn) -> None:
        self.conn = conn

    async def initialize(self, protocol_version: int, client_capabilities=None, client_info=None, **_: Any) -> InitializeResponse:
        log.info("initialize from %s (protocol %s)", client_info.name if client_info else "?", protocol_version)
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                prompt_capabilities=PromptCapabilities(embedded_context=True),
                mcp_capabilities=McpCapabilities(http=True, sse=True),
            ),
            agent_info=Implementation(name=AGENT_NAME, title=AGENT_TITLE, version=__version__),
            auth_methods=[],
        )

    # -- sessions -------------------------------------------------------------

    async def new_session(self, cwd: str, mcp_servers=None, additional_directories=None, **kwargs: Any) -> NewSessionResponse:
        # The SDK spreads the request's _meta into keyword arguments; IntelliJ IDEA puts its skill roots there.
        extra_roots = [*(additional_directories or []), *(kwargs.get("additionalRoots") or [])]
        skills = {s.name: s for s in discover(Path(cwd), extra_roots)}
        mounts, mcp_tools = await mount_all(mcp_servers or [], cwd)
        session = Session(
            id=uuid4().hex,
            cwd=cwd,
            chat=make_chat(system_prompt(cwd, catalog(list(skills.values())), [t.tool for t in mcp_tools.values()])),
            workspace=Workspace(Path(cwd).resolve(), readable_roots=_skill_dirs(skills)),
            extra_roots=extra_roots,
            mounts=mounts,
            mcp_tools=mcp_tools,
            skills=skills,
        )
        self.sessions[session.id] = session
        log.info("session %s in %s: %d skills, %d IDE tools", session.id, cwd, len(skills), len(mcp_tools))
        asyncio.create_task(self._announce_commands(session))  # right after the response goes out
        return NewSessionResponse(
            session_id=session.id,
            modes=SessionModeState(current_mode_id=session.mode, available_modes=MODES),
        )

    async def _announce_commands(self, session: Session) -> None:
        await asyncio.sleep(0.1)
        hint = AvailableCommandInput(UnstructuredCommandInput(hint="what to do with this skill"))
        commands = [
            AvailableCommand(name="skills", description="List the skills and IDE tools this session can use"),
            AvailableCommand(name="reload", description="Rescan the skill directories"),
            *(AvailableCommand(name=s.name, description=s.description[:200], input=hint) for s in session.skills.values()),
        ]
        await self.conn.session_update(session.id, AvailableCommandsUpdate(available_commands=commands))

    async def set_session_mode(self, session_id: str, mode_id: str, **_: Any) -> SetSessionModeResponse:
        session = self._session(session_id)
        if mode_id not in {m.id for m in MODES}:
            raise RequestError.invalid_params({"modeId": mode_id})
        session.mode = mode_id
        await self.conn.session_update(session_id, CurrentModeUpdate(current_mode_id=mode_id))
        return SetSessionModeResponse()

    async def cancel(self, session_id: str, **_: Any) -> None:
        session = self.sessions.get(session_id)
        if session and session.task:
            session.task.cancel()

    def _session(self, session_id: str) -> Session:
        try:
            return self.sessions[session_id]
        except KeyError:
            raise RequestError.invalid_params({"sessionId": session_id}) from None

    # -- the prompt turn ------------------------------------------------------

    async def prompt(self, session_id: str, prompt: list[Any], **_: Any) -> PromptResponse:
        session = self._session(session_id)
        text = self._render_prompt(prompt, session)

        command, rest = _parse_command(text)
        if command == "skills":
            await self.say(session_id, self._skills_overview(session))
            return PromptResponse(stop_reason="end_turn")
        if command == "reload":
            session.skills = {s.name: s for s in discover(Path(session.cwd), session.extra_roots)}
            session.workspace.readable_roots = _skill_dirs(session.skills)
            await self._announce_commands(session)
            await self.say(session_id, f"Rescanned: {len(session.skills)} skills.")
            return PromptResponse(stop_reason="end_turn")
        if command in session.skills:
            skill = session.skills[command]
            text = f"{rest or 'Apply this skill to the current task.'}\n\n<skill name=\"{skill.name}\">\n{skill_body(skill)}\n</skill>\nFollow the skill above."

        if session.chat is None:
            await self.say(session_id, NO_MODEL_MESSAGE)
            return PromptResponse(stop_reason="end_turn")

        session.task = asyncio.create_task(self._run_turn(session, text))
        try:
            stop = await session.task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            stop = "cancelled"
        except Exception as e:  # noqa: BLE001
            log.exception("prompt failed")
            await self.say(session_id, f"\n\n**Error:** {type(e).__name__}: {e}")
            stop = "end_turn"
        finally:
            session.task = None
        return PromptResponse(stop_reason=stop)

    async def _run_turn(self, session: Session, text: str) -> str:
        chat = session.chat
        chat.add_user(text)
        for _ in range(MAX_STEPS):
            turn = await chat.step(session.tool_specs, lambda chunk: self.say(session.id, chunk))
            if turn.stop != "end_turn":
                return turn.stop
            if not turn.tool_calls:
                return "end_turn"
            results = [await self._call_tool(session, call) for call in turn.tool_calls]
            chat.add_tool_results(results)
        await self.say(session.id, "\n\nStopping: too many steps in one turn.")
        return "max_turn_requests"

    # -- tool calls, as the IDE sees them --------------------------------------

    async def _call_tool(self, session: Session, call: ToolCall) -> ToolResult:
        mcp = session.mcp_tools.get(call.name)
        if mcp:
            kind, title, needs_permission = mcp.kind, mcp.title, mcp.kind in {"execute", "edit", "delete"}
        elif call.name == "load_skill":
            kind, title, needs_permission = "read", f"Load skill {call.arguments.get('name', '?')}", False
        else:
            kind, title, needs_permission = TOOL_KIND.get(call.name, "other"), describe(call.name, call.arguments), call.name in NEEDS_PERMISSION

        locations = self._locations(session, call)
        await self.conn.session_update(
            session.id,
            ToolCallStart(tool_call_id=call.id, title=title, name=call.name, kind=kind, status="pending", raw_input=call.arguments, locations=locations),
        )

        allowed, reason = await self._authorize(session, call, title, kind, needs_permission)
        if not allowed:
            await self.conn.session_update(session.id, ToolCallProgress(tool_call_id=call.id, status="failed", content=[_text(reason)]))
            return ToolResult(call.id, reason, is_error=True)

        await self.conn.session_update(session.id, ToolCallProgress(tool_call_id=call.id, status="in_progress"))
        if mcp:
            try:
                text, is_error = await mcp.mount.call(mcp.tool, call.arguments)
            except Exception as e:  # noqa: BLE001
                text, is_error = f"{type(e).__name__}: {e}", True
            out = ToolOutput(text, is_error=is_error)
        elif call.name == "load_skill":
            skill = session.skills.get(str(call.arguments.get("name", "")))
            out = ToolOutput(skill_body(skill)) if skill else ToolOutput(f"Unknown skill. Available: {', '.join(session.skills) or 'none'}", is_error=True)
        else:
            out = await run_tool(session.workspace, call.name, call.arguments)

        if out.diff:
            path, old, new = out.diff
            content = [FileEditToolCallContent(path=path, old_text=old, new_text=new)]
        else:
            content = [_text(out.text[:4000])]
        await self.conn.session_update(
            session.id,
            ToolCallProgress(
                tool_call_id=call.id,
                status="failed" if out.is_error else "completed",
                content=content,
                locations=[ToolCallLocation(path=p) for p in out.locations] or None,
                raw_output=out.text[:4000],
            ),
        )
        return ToolResult(call.id, out.text, out.is_error)

    async def _authorize(self, session: Session, call: ToolCall, title: str, kind: str, needs_permission: bool) -> tuple[bool, str]:
        if not needs_permission:
            return True, ""
        if session.mode == "ask":
            return False, "Not allowed in Ask mode. Switch the session to Build or Brave to let me change things or run commands."
        if session.mode == "brave" or call.name in session.always_allowed:
            return True, ""
        response = await self.conn.request_permission(
            session.id,
            ToolCallUpdate(tool_call_id=call.id, title=title, kind=kind, status="pending", raw_input=call.arguments),
            [
                PermissionOption(option_id="allow_once", name="Allow once", kind="allow_once"),
                PermissionOption(option_id="allow_always", name=f"Always allow {call.name} in this session", kind="allow_always"),
                PermissionOption(option_id="reject_once", name="Reject", kind="reject_once"),
            ],
        )
        outcome = response.outcome
        if outcome.outcome == "cancelled":
            raise asyncio.CancelledError
        if outcome.option_id == "allow_always":
            session.always_allowed.add(call.name)
        if outcome.option_id.startswith("allow"):
            return True, ""
        return False, "The user rejected this action."

    # -- helpers --------------------------------------------------------------

    async def say(self, session_id: str, text: str) -> None:
        await self.conn.session_update(session_id, AgentMessageChunk(content=TextContentBlock(text=text)))

    def _skills_overview(self, session: Session) -> str:
        lines = ["**Skills**"] + [f"- `/{s.name}` · {s.description} _(from {s.source}: `{s.directory}`)_" for s in session.skills.values()]
        if len(lines) == 1:
            lines.append("- none found (looked in ~/.claude/skills, <project>/.claude/skills, MYAGENT_SKILL_DIRS and the IDE's roots)")
        lines.append("\n**IDE tools (MCP)**")
        for mount in session.mounts:
            lines.append(f"- `{mount.name}`: {', '.join(t.name for t in mount.tools)}")
        if not session.mounts:
            lines.append("- none: the client did not pass MCP servers with this session")
        return "\n".join(lines)

    def _render_prompt(self, blocks: list[Any], session: Session) -> str:
        parts: list[str] = []
        for block in blocks:
            kind = getattr(block, "type", None)
            if kind == "text":
                parts.append(block.text)
            elif kind == "resource":
                resource = block.resource
                body_text = getattr(resource, "text", None) or "(binary resource)"
                parts.append(f'<attached uri="{resource.uri}">\n{body_text}\n</attached>')
            elif kind == "resource_link":
                path = Path(block.uri.removeprefix("file://"))
                session.workspace.attached.add(path.resolve())
                parts.append(f"(attached file: {block.uri})")
            else:
                parts.append(f"({kind} content is not supported by this agent)")
        return "\n\n".join(parts).strip()

    @staticmethod
    def _locations(session: Session, call: ToolCall) -> list[ToolCallLocation] | None:
        if call.name in {"read_file", "write_file"} and call.arguments.get("path"):
            return [ToolCallLocation(path=str(session.workspace.root / call.arguments["path"]))]
        if call.name == "load_skill":
            skill = session.skills.get(str(call.arguments.get("name", "")))
            return [ToolCallLocation(path=str(skill.path))] if skill else None
        return None


def _skill_dirs(skills: dict[str, Skill]) -> set[Path]:
    """Skill directories are readable: SKILL.md points the model at the reference files next to it."""
    return {skill.directory.resolve() for skill in skills.values()}


def _parse_command(text: str) -> tuple[str | None, str]:
    """``/name the rest`` → (``name``, ``the rest``); anything else → (None, text)."""
    if text.startswith("/"):
        head, _, rest = text[1:].partition(" ")
        head = head.split("\n", 1)[0].strip()
        if head:
            return head, rest.strip()
    return None, text


def _text(text: str) -> ContentToolCallContent:
    return ContentToolCallContent(content=TextContentBlock(text=text))

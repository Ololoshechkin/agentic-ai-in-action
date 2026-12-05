"""The ACP side of the agent.

This file is the whole integration with the IDE. There is no IDE plugin:
every chat bubble, tool-call card, diff and permission dialog you see comes
from one of the protocol messages sent here.

Flow (see the "one prompt turn on the wire" slide):

    initialize      -> capabilities + who we are
    session/new     -> a Session with its cwd; the Chat (model) is built on the first prompt
    session/prompt  -> run the agent loop:
                         model step -> streamed text (agent_message_chunk)
                                    -> tool calls (tool_call / tool_call_update)
                                    -> ask the user first (session/request_permission)
                       return the stop reason
    session/cancel  -> cancel the running turn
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
)

from . import AGENT_NAME, AGENT_TITLE, __version__
from .llm import Chat, ToolCall, ToolResult, choose_model, make_chat
from .prompts import NO_MODEL_MESSAGE, system_prompt
from .settings import SETTINGS_FILE, load_settings
from .tools import NEEDS_PERMISSION, TOOL_KIND, TOOL_SPECS, Workspace, describe, run_tool

log = logging.getLogger(__name__)

MAX_STEPS = 60  # model calls per prompt turn
MAX_CARRY_OVER = 30_000  # characters of conversation handed to a newly selected model

# Session modes are the guardrail levels the user picks in the IDE.
MODES = [
    SessionMode(id="ask", name="Ask", description="Read-only: no edits, no commands"),
    SessionMode(id="build", name="Build", description="Edits and commands ask for permission"),
    SessionMode(id="brave", name="Brave", description="Full autonomy: no questions asked"),
]
DEFAULT_MODE = "build"


@dataclass
class Session:
    id: str
    cwd: str
    chat: Chat | None
    workspace: Workspace
    mode: str = DEFAULT_MODE
    always_allowed: set[str] = field(default_factory=set)  # tools the user approved "always"
    task: asyncio.Task | None = None  # the running prompt turn, if any
    chat_key: tuple[str | None, str | None] | None = None  # (provider, model) of `chat`; None = not built yet
    history: list[tuple[str, str]] = field(default_factory=list)  # plain-text transcript, survives model switches
    carry_over: bool = False  # hand `history` to the model with the next message


class MyAgent(Agent):
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}

    # -- connection -----------------------------------------------------------

    def on_connect(self, conn) -> None:
        self.conn = conn  # the client (IDE) as seen from the agent

    async def initialize(self, protocol_version: int, client_capabilities=None, client_info=None, **_: Any) -> InitializeResponse:
        log.info("initialize from %s (protocol %s)", client_info.name if client_info else "?", protocol_version)
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                prompt_capabilities=PromptCapabilities(embedded_context=True),
                mcp_capabilities=McpCapabilities(),  # step 2 teaches the agent to use MCP servers
            ),
            agent_info=Implementation(name=AGENT_NAME, title=AGENT_TITLE, version=__version__),
            auth_methods=[],
        )

    # -- sessions -------------------------------------------------------------

    async def new_session(self, cwd: str, mcp_servers=None, **_: Any) -> NewSessionResponse:
        session = Session(
            id=uuid4().hex,
            cwd=cwd,
            chat=None,
            workspace=Workspace(Path(cwd).resolve()),
        )
        self.sessions[session.id] = session
        log.info("session %s in %s", session.id, cwd)
        return NewSessionResponse(
            session_id=session.id,
            modes=SessionModeState(current_mode_id=session.mode, available_modes=MODES),
        )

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
        try:
            notice = self._sync_model(session)
        except Exception as e:  # noqa: BLE001 - a bad settings file must not kill the session
            log.exception("cannot select model")
            await self.say(session_id, f"**Cannot select the model:** {e}\n\nFix `{SETTINGS_FILE}` or the agent's environment.")
            return PromptResponse(stop_reason="end_turn")
        if session.chat is None:
            await self.say(session_id, NO_MODEL_MESSAGE)
            return PromptResponse(stop_reason="end_turn")
        if notice:
            await self.say(session_id, notice)

        # The turn runs as its own task so session/cancel can stop it cleanly.
        session.task = asyncio.create_task(self._run_turn(session, text))
        try:
            stop = await session.task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():  # the connection is going away, not the user
                raise
            stop = "cancelled"
        except Exception as e:  # noqa: BLE001 - surface the error in the chat, keep the session alive
            log.exception("prompt failed")
            await self.say(session_id, f"\n\n**Error:** {type(e).__name__}: {e}")
            stop = "end_turn"
        finally:
            session.task = None
        return PromptResponse(stop_reason=stop)

    async def _run_turn(self, session: Session, text: str) -> str:
        chat = session.chat
        message = text
        if session.carry_over:
            message = _previous_conversation(session.history) + text
            session.carry_over = False
        chat.add_user(message)
        session.history.append(("user", text))
        for _ in range(MAX_STEPS):
            turn = await chat.step(TOOL_SPECS, lambda chunk: self.say(session.id, chunk))
            if turn.text.strip():
                session.history.append(("assistant", turn.text.strip()))
            if turn.stop != "end_turn":
                return turn.stop  # max_tokens or refusal: the model could not finish
            if not turn.tool_calls:
                return "end_turn"
            results = [await self._call_tool(session, call) for call in turn.tool_calls]
            chat.add_tool_results(results)
        await self.say(session.id, "\n\nStopping: too many steps in one turn.")
        return "max_turn_requests"

    def _sync_model(self, session: Session) -> str | None:
        """(Re)build the session's chat if the selected provider or model changed.

        Called before every prompt turn, so an edit of the settings file (by the
        user or by the agent itself) takes effect with the next message. Returns a
        short notice for the chat when the model was switched.
        """
        provider, model = choose_model(load_settings(session.workspace.root))
        key = (provider, model)
        if key == session.chat_key:
            return None
        chat = make_chat(system_prompt(session.cwd, provider, model), provider, model)
        first = session.chat_key is None
        session.chat, session.chat_key = chat, key
        if first or chat is None:
            return None
        session.carry_over = bool(session.history)
        return f"_Switched model to `{provider}` / `{model}`._\n\n"

    # -- tool calls, as the IDE sees them --------------------------------------

    async def _call_tool(self, session: Session, call: ToolCall) -> ToolResult:
        kind = TOOL_KIND.get(call.name, "other")
        title = describe(call.name, call.arguments)
        locations = self._locations(session, call)
        await self.conn.session_update(
            session.id,
            ToolCallStart(tool_call_id=call.id, title=title, name=call.name, kind=kind, status="pending", raw_input=call.arguments, locations=locations),
        )

        allowed, reason = await self._authorize(session, call, title, kind)
        if not allowed:
            await self.conn.session_update(
                session.id,
                ToolCallProgress(tool_call_id=call.id, status="failed", content=[_text(reason)]),
            )
            return ToolResult(call.id, reason, is_error=True)

        await self.conn.session_update(session.id, ToolCallProgress(tool_call_id=call.id, status="in_progress"))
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

    async def _authorize(self, session: Session, call: ToolCall, title: str, kind: str) -> tuple[bool, str]:
        """Apply the session mode; ask the user through the IDE when needed."""
        if call.name not in NEEDS_PERMISSION:
            return True, ""
        if session.mode == "ask":
            return False, "Not allowed in Ask mode. Switch the session to Build or Brave to let me edit files or run commands."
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
        if outcome.outcome == "cancelled":  # the user cancelled the whole turn meanwhile
            raise asyncio.CancelledError
        if outcome.option_id == "allow_always":
            session.always_allowed.add(call.name)
        if outcome.option_id.startswith("allow"):
            return True, ""
        return False, "The user rejected this action."

    # -- helpers --------------------------------------------------------------

    async def say(self, session_id: str, text: str) -> None:
        """Stream a piece of the answer to the IDE."""
        await self.conn.session_update(session_id, AgentMessageChunk(content=TextContentBlock(text=text)))

    def _render_prompt(self, blocks: list[Any], session: Session) -> str:
        """Turn ACP content blocks (text, attached files, selections) into one message."""
        parts: list[str] = []
        for block in blocks:
            kind = getattr(block, "type", None)
            if kind == "text":
                parts.append(block.text)
            elif kind == "resource":  # embedded context: the IDE sends the file or selection inline
                resource = block.resource
                body = getattr(resource, "text", None) or "(binary resource)"
                parts.append(f'<attached uri="{resource.uri}">\n{body}\n</attached>')
            elif kind == "resource_link":  # a reference the agent may read on demand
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
        return None


def _previous_conversation(history: list[tuple[str, str]]) -> str:
    """The transcript so far, as a preamble for a model that just took over."""
    body = "\n\n".join(f"{role}: {text}" for role, text in history)
    if len(body) > MAX_CARRY_OVER:
        body = "…" + body[-MAX_CARRY_OVER:]
    return (
        "<previous_conversation note=\"held with another model; tool calls and results omitted\">\n"
        f"{body}\n</previous_conversation>\n\n"
    )


def _text(text: str) -> ContentToolCallContent:
    return ContentToolCallContent(content=TextContentBlock(text=text))

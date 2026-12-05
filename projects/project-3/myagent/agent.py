"""The ACP side of the agent - step 3: an agent that orchestrates agents.

New compared with project-2:

- ``/agents`` lists the delegates, ``/delegate <agent> <task>`` runs one task on
  one of them, ``/workflow <task>`` runs implement -> verify -> repair across them.
- The model gets a ``delegate`` tool, so it can decide to hand work over itself.
- Children are shown to the IDE as subagent sessions (``subagent_update``) when
  the client supports it, flattened into the chat otherwise; their permission
  requests are brokered into the IDE's own dialog.
- The model can be switched mid-chat: ``.myagent/model.json`` is re-read at the
  start of every turn (``/model`` writes it). A new model gets the conversation
  so far from the session log ``.myagent/sessions/<id>.log``.

Steps 1 and 2 (streaming, tool calls, permissions, modes, IDE tools, skills)
are unchanged.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from acp import PROTOCOL_VERSION, Agent, RequestError
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentPlanUpdate,
    AllowedOutcome,
    AvailableCommand,
    AvailableCommandInput,
    AvailableCommandsUpdate,
    ContentToolCallContent,
    CurrentModeUpdate,
    DeniedOutcome,
    FileEditToolCallContent,
    Implementation,
    InitializeResponse,
    McpCapabilities,
    NewSessionResponse,
    PermissionOption,
    PlanEntry,
    PromptCapabilities,
    PromptResponse,
    RequestPermissionResponse,
    SessionMode,
    SessionModeState,
    SessionUpdateSubagentUpdate,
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
from .orchestra import AgentSpec, DelegateResult, run_delegate, specs
from .prompts import NO_MODEL_MESSAGE, system_prompt
from .settings import ModelSettings, SessionLog, load_settings, parse_model_command, save_settings, settings_path, with_history
from .skills import Skill, body as skill_body, catalog, discover
from .tools import NEEDS_PERMISSION, TOOL_KIND, TOOL_SPECS, ToolOutput, Workspace, describe, run_tool
from .workflow import Check, CheckResult, Stage, fmt_duration, load_config, run_workflow

log = logging.getLogger(__name__)

MAX_STEPS = 60

MODES = [
    SessionMode(id="ask", name="Ask", description="Read-only: no edits, no commands, no delegation"),
    SessionMode(id="build", name="Build", description="Edits, commands and delegates ask for permission"),
    SessionMode(id="brave", name="Brave", description="Full autonomy: no questions asked"),
]
DEFAULT_MODE = "build"

LOAD_SKILL = ToolSpec(
    "load_skill",
    "Load the full instructions of a skill by name. Use it as soon as a task matches a skill's description.",
    {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False},
)
DELEGATE = ToolSpec(
    "delegate",
    "Hand a self-contained task to another coding agent over ACP and get its final answer. "
    "Agents: claude, codex, gemini, self. The task must contain everything the agent needs; it runs in the same workspace.",
    {
        "type": "object",
        "properties": {"agent": {"type": "string", "enum": ["claude", "codex", "gemini", "self"]}, "task": {"type": "string"}},
        "required": ["agent", "task"],
        "additionalProperties": False,
    },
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
    raw_mcp_servers: list[Any]  # as the IDE sent them: forwarded to delegates
    system: str
    log: SessionLog
    settings: ModelSettings | None = None  # what ``chat`` was built from
    previous: ModelSettings | None = None  # set after a switch until the new model has seen the history
    mode: str = DEFAULT_MODE
    always_allowed: set[str] = field(default_factory=set)
    task: asyncio.Task | None = None
    children: int = 0

    @property
    def tool_specs(self) -> list[ToolSpec]:
        return [*TOOL_SPECS, LOAD_SKILL, DELEGATE, *(t.spec for t in self.mcp_tools.values())]


class MyAgent(Agent):
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self.subagents = False  # does the client render child sessions?

    # -- connection -----------------------------------------------------------

    def on_connect(self, conn) -> None:
        self.conn = conn

    async def initialize(self, protocol_version: int, client_capabilities=None, client_info=None, **_: Any) -> InitializeResponse:
        self.subagents = bool(client_capabilities and client_capabilities.subagents is not None)
        log.info("initialize from %s (protocol %s, subagents=%s)", client_info.name if client_info else "?", protocol_version, self.subagents)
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
        extra_roots = [*(additional_directories or []), *(kwargs.get("additionalRoots") or [])]
        skills = {s.name: s for s in discover(Path(cwd), extra_roots)}
        mounts, mcp_tools = await mount_all(mcp_servers or [], cwd)
        system = system_prompt(cwd, catalog(list(skills.values())), [t.tool for t in mcp_tools.values()], list(specs()))
        settings = load_settings(cwd)
        session_id = uuid4().hex
        session = Session(
            id=session_id,
            cwd=cwd,
            chat=make_chat(system, settings),
            workspace=Workspace(Path(cwd).resolve()),
            extra_roots=extra_roots,
            mounts=mounts,
            mcp_tools=mcp_tools,
            skills=skills,
            raw_mcp_servers=list(mcp_servers or []),
            system=system,
            log=SessionLog(cwd, session_id),
            settings=settings,
        )
        self.sessions[session.id] = session
        log.info("session %s in %s: %d skills, %d IDE tools, model %s", session.id, cwd, len(skills), len(mcp_tools), settings.label())
        asyncio.create_task(self._announce_commands(session))
        return NewSessionResponse(session_id=session.id, modes=SessionModeState(current_mode_id=session.mode, available_modes=MODES))

    async def _announce_commands(self, session: Session) -> None:
        await asyncio.sleep(0.1)
        hint = AvailableCommandInput(UnstructuredCommandInput(hint="what to do with this skill"))
        commands = [
            AvailableCommand(name="agents", description="List the agents this agent can delegate to"),
            AvailableCommand(name="model", description="Show or switch the model (keeps the conversation)", input=AvailableCommandInput(UnstructuredCommandInput(hint="<provider> [model] [effort]  |  effort <level>"))),
            AvailableCommand(name="delegate", description="Run one task on another agent over ACP", input=AvailableCommandInput(UnstructuredCommandInput(hint="<claude|codex|gemini|self> <task>"))),
            AvailableCommand(name="workflow", description="Implement → verify → repair across agents", input=AvailableCommandInput(UnstructuredCommandInput(hint="task"))),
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
        await self._sync_model(session)  # every turn starts from .myagent/model.json
        text = self._render_prompt(prompt, session)
        command, rest = _parse_command(text)

        if command == "model":
            await self._model_command(session, rest)
            return PromptResponse(stop_reason="end_turn")
        if command == "agents":
            await self.say(session_id, self._agents_overview())
            return PromptResponse(stop_reason="end_turn")
        if command == "skills":
            await self.say(session_id, self._skills_overview(session))
            return PromptResponse(stop_reason="end_turn")
        if command == "reload":
            session.skills = {s.name: s for s in discover(Path(session.cwd), session.extra_roots)}
            await self._announce_commands(session)
            await self.say(session_id, f"Rescanned: {len(session.skills)} skills.")
            return PromptResponse(stop_reason="end_turn")
        if command in ("delegate", "workflow"):
            if session.mode == "ask":
                await self.say(session_id, f"`/{command}` needs Build or Brave mode: other agents will change files.")
                return PromptResponse(stop_reason="end_turn")
            work = self._delegate_command(session, rest) if command == "delegate" else self._workflow_command(session, rest)
            return PromptResponse(stop_reason=await self._guarded(session, work))
        if command in session.skills:
            skill = session.skills[command]
            text = f"{rest or 'Apply this skill to the current task.'}\n\n<skill name=\"{skill.name}\">\n{skill_body(skill)}\n</skill>\nFollow the skill above."

        if session.chat is None:
            await self.say(session_id, NO_MODEL_MESSAGE)
            return PromptResponse(stop_reason="end_turn")
        return PromptResponse(stop_reason=await self._guarded(session, self._run_turn(session, text)))

    async def _guarded(self, session: Session, work) -> str:
        """Run a turn's work as a cancellable task; report failures in the chat."""
        session.task = asyncio.create_task(work)
        try:
            return await session.task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return "cancelled"
        except Exception as e:  # noqa: BLE001
            log.exception("turn failed")
            await self.say(session.id, f"\n\n**Error:** {type(e).__name__}: {e}")
            return "end_turn"
        finally:
            session.task = None

    async def _run_turn(self, session: Session, text: str) -> str:
        chat, journal, settings = session.chat, session.log, session.settings
        message = text
        if session.previous is not None:  # a fresh model: give it the conversation so far
            history = journal.render()
            if history:
                message = with_history(history, journal.path, session.previous, text)
            session.previous = None
        journal.write("user", text)
        chat.add_user(message)
        for _ in range(MAX_STEPS):
            turn = await chat.step(session.tool_specs, lambda chunk: self.say(session.id, chunk))
            if turn.text:
                journal.write("assistant", turn.text, settings)
            if turn.stop != "end_turn":
                return turn.stop
            if not turn.tool_calls:
                return "end_turn"
            for call in turn.tool_calls:
                journal.write("tool_call", f"{call.name} {json.dumps(call.arguments, ensure_ascii=False)}", settings, id=call.id)
            results = [await self._call_tool(session, call) for call in turn.tool_calls]
            for r in results:
                journal.write("tool_result", r.content, settings, id=r.call_id, error=r.is_error)
            chat.add_tool_results(results)
        await self.say(session.id, "\n\nStopping: too many steps in one turn.")
        return "max_turn_requests"

    # -- model switching ------------------------------------------------------

    async def _sync_model(self, session: Session) -> None:
        """Rebuild the chat if ``.myagent/model.json`` (or the environment) now asks for another model."""
        wanted = load_settings(session.cwd)
        if wanted == session.settings:
            return
        old = session.settings or ModelSettings(None)
        try:
            chat = make_chat(session.system, wanted)
        except Exception as e:  # noqa: BLE001 - e.g. a missing SDK or API key
            log.exception("cannot switch to %s", wanted.label())
            await self.say(session.id, f"**Cannot switch to {wanted.label()}:** {type(e).__name__}: {e}. Still on {old.label()}.\n\n")
            return
        session.chat, session.settings = chat, wanted
        if session.previous is None:
            session.previous = old
        session.log.write("switch", f"{old.label()} -> {wanted.label()}")
        log.info("session %s: model %s -> %s", session.id, old.label(), wanted.label())
        await self.say(session.id, f"_Model: {old.label()} → **{wanted.label()}** (history comes along from `{session.log.path.name}`)_\n\n")

    async def _model_command(self, session: Session, rest: str) -> None:
        current = session.settings or ModelSettings(None)
        path = settings_path(session.cwd)
        if not rest:
            await self.say(
                session.id,
                f"**Model:** {current.label()}\n\nSet in `{path}` (re-read every turn) or the environment. Switch with "
                "`/model <provider> [model] [effort]` (providers: anthropic, openai, gemini, ollama, fake) "
                "or `/model effort <level>`. The conversation is kept: the new model reads the session log.",
            )
            return
        parsed = parse_model_command(rest, current)
        if isinstance(parsed, str):
            await self.say(session.id, parsed)
            return
        save_settings(session.cwd, parsed)
        await self._sync_model(session)
        if session.settings == parsed:
            await self.say(session.id, f"Saved to `{path}`.")

    # -- orchestration --------------------------------------------------------

    async def _delegate_command(self, session: Session, rest: str) -> str:
        agent_id, _, task = rest.partition(" ")
        spec = specs().get(agent_id.strip().lower())
        if not spec or not task.strip():
            await self.say(session.id, "Usage: `/delegate <claude|codex|gemini|self> <task>`")
            return "end_turn"
        session.log.write("user", f"/delegate {spec.id} {task.strip()}")
        log.info("session %s: /delegate %s: %s", session.id[:8], spec.id, task.strip()[:120])
        result = await self._delegate(session, spec, task.strip())
        session.log.write("delegate", result.text, agent=spec.id, stop=result.stop_reason)
        await self.say(session.id, f"\n\n**{spec.title} finished** ({result.stop_reason}) in {fmt_duration(result.seconds)}.")
        return "end_turn"

    async def _workflow_command(self, session: Session, task: str) -> str:
        task = task.strip()
        if not task:
            await self.say(session.id, "Usage: `/workflow <task>`")
            return "end_turn"
        cfg = load_config(Path(session.cwd))
        known = specs()
        for role in (cfg.implementer, cfg.repairer, *([cfg.reviewer] if cfg.reviewer else [])):
            if role not in known:
                await self.say(session.id, f"Unknown agent `{role}` in `.myagent/workflow.json`; known: {', '.join(known)}")
                return "end_turn"
        session.log.write("user", f"/workflow {task}")
        log.info("session %s: /workflow %s", session.id[:8], task[:120])
        await self.say(
            session.id,
            f"**Workflow** · implement: {known[cfg.implementer].title} → checks: {', '.join(f'`{c.command}`' for c in cfg.checks) or 'none'}"
            f" → repair: {known[cfg.repairer].title} (max {cfg.max_repairs})" + (f" → review: {known[cfg.reviewer].title}" if cfg.reviewer else "") + "\n\n",
        )
        observer = WorkflowObserver(self, session, known, {c.name: c.command for c in cfg.checks})

        async def delegate(agent_id: str, prompt: str) -> DelegateResult:
            stage = observer.current  # the child's session in the IDE is titled after the stage it serves
            return await self._delegate(session, known[agent_id], prompt, f"{stage.kind} (stage {stage.index})" if stage else None)

        async def run_check(check: Check) -> CheckResult:
            session.children += 1
            call = ToolCall(f"check-{session.children}", "run_command", {"command": check.command, "timeout_seconds": check.timeout})
            result = await self._call_tool(session, call)
            if result.is_error and ("rejected" in result.content or "Ask mode" in result.content):
                return CheckResult("blocked", result.content)
            return CheckResult("fail" if result.is_error else "pass", result.content)

        report = await run_workflow(task, Path(session.cwd), cfg, delegate, run_check, observer)
        await observer.close()
        session.log.write("assistant", report)
        log.info("session %s: workflow done: %s", session.id[:8], report.splitlines()[0])
        await self.say(session.id, "\n\n" + report)
        return "end_turn"

    async def _delegate(self, session: Session, spec: AgentSpec, task: str, stage: str | None = None) -> DelegateResult:
        bridge = IdeBridge(self, session, stage)
        return await run_delegate(spec, task, session.cwd, session.raw_mcp_servers, bridge)

    def _agents_overview(self) -> str:
        lines = ["**Agents I can delegate to** (override a command with `MYAGENT_AGENT_<ID>`):"]
        lines += [f"- `{s.id}` · {s.title} · `{' '.join(s.command)}`" for s in specs().values()]
        lines.append("\nUse `/delegate <id> <task>` or `/workflow <task>`; the model can also call the `delegate` tool.")
        return "\n".join(lines)

    # -- tool calls, as the IDE sees them --------------------------------------

    async def _call_tool(self, session: Session, call: ToolCall) -> ToolResult:
        mcp = session.mcp_tools.get(call.name)
        if mcp:
            kind, title, needs_permission = mcp.kind, mcp.title, mcp.kind in {"execute", "edit", "delete"}
        elif call.name == "load_skill":
            kind, title, needs_permission = "read", f"Load skill {call.arguments.get('name', '?')}", False
        elif call.name == "delegate":
            kind, title, needs_permission = "execute", f"Delegate to {call.arguments.get('agent', '?')}", True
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
        elif call.name == "delegate":
            spec = specs().get(str(call.arguments.get("agent", "")))
            if not spec:
                out = ToolOutput("Unknown agent; use claude, codex, gemini or self.", is_error=True)
            else:
                result = await self._delegate(session, spec, str(call.arguments.get("task", "")))
                out = ToolOutput(f"{spec.title} finished with {result.stop_reason} in {fmt_duration(result.seconds)}.\n\n{result.text}", is_error=not result.ok)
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
            return False, "Not allowed in Ask mode. Switch the session to Build or Brave to let me change things, run commands or delegate."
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


class IdeBridge:
    """Connects a delegate to the IDE: child sessions, forwarded updates, brokered permissions.

    With a client that supports subagents, each child is its own session in the
    IDE (``subagent_update``) and its events flow under that id. Otherwise the
    child's text and tool calls are flattened into the parent transcript. Inside
    a workflow the child is titled after its stage ("Codex: implement (stage 1)"),
    so the IDE always says which agent is doing what.
    """

    def __init__(self, agent: MyAgent, session: Session, stage: str | None = None) -> None:
        self.agent = agent
        self.session = session
        self.stage = stage

    def title(self, spec: AgentSpec) -> str:
        return f"{spec.title}: {self.stage}" if self.stage else spec.title

    async def announce(self, spec: AgentSpec, task: str) -> str:
        self.session.children += 1
        child_id = f"{self.session.id}:{spec.id}:{self.session.children}"
        if self.agent.subagents:
            await self.agent.conn.session_update(
                self.session.id,
                SessionUpdateSubagentUpdate(session_id=child_id, title=self.title(spec), description=task[:200], state={"state": "running"}, cwd=self.session.cwd),
            )
        else:
            await self.agent.say(self.session.id, f"\n\n**→ {self.title(spec)}**: {task.splitlines()[0][:160]}\n\n")
        return child_id

    async def forward(self, child_id: str, update: Any) -> None:
        if self.agent.subagents:
            await self.agent.conn.session_update(child_id, update)
            return
        kind = update.session_update
        if kind == "agent_message_chunk":
            await self.agent.conn.session_update(self.session.id, update)
        elif kind in ("tool_call", "tool_call_update"):  # keep ids unique in the parent
            await self.agent.conn.session_update(self.session.id, update.model_copy(update={"tool_call_id": f"{child_id}:{update.tool_call_id}"}))
        # thoughts, plans and commands of the child are dropped in flat mode

    async def permission(self, child_id: str, spec: AgentSpec, tool_call: ToolCallUpdate, options: list) -> RequestPermissionResponse:
        mode = self.session.mode
        if mode == "brave":
            pick = next((o for o in options if o.kind == "allow_once"), None) or next((o for o in options if o.kind == "allow_always"), None)
            if pick:
                return RequestPermissionResponse(outcome=AllowedOutcome(option_id=pick.option_id))
        if mode == "ask":
            reject = next((o for o in options if o.kind.startswith("reject")), None)
            return RequestPermissionResponse(outcome=AllowedOutcome(option_id=reject.option_id) if reject else DeniedOutcome())
        shown = tool_call.model_copy(update={"title": f"[{self.title(spec)}] {tool_call.title or tool_call.tool_call_id}"})
        if self.agent.subagents:
            return await self.agent.conn.request_permission(child_id, shown, options)
        shown = shown.model_copy(update={"tool_call_id": f"{child_id}:{shown.tool_call_id}"})
        return await self.agent.conn.request_permission(self.session.id, shown, options)

    async def finished(self, child_id: str, stop_reason: str) -> None:
        if self.agent.subagents:
            await self.agent.conn.session_update(self.session.id, SessionUpdateSubagentUpdate(session_id=child_id, state={"state": "idle"}))
        else:
            await self.agent.say(self.session.id, f"\n\n_← {stop_reason}_\n\n")


_PRIORITY = {"implement": "high", "repair": "high", "check": "medium", "review": "low"}


class WorkflowObserver:
    """Tells the IDE which stage of a workflow runs on which agent, through every channel it renders.

    When a stage starts and when it ends: a line in the chat, a tool-call card
    that stays *in progress* while the stage runs, an ACP ``plan`` listing the
    stages done, running and ahead, an entry in the session journal
    (``.myagent/sessions/<id>.log``) and an INFO line in the log.
    """

    def __init__(self, agent: MyAgent, session: Session, known: dict[str, AgentSpec], commands: dict[str, str]) -> None:
        self.agent, self.session, self.known, self.commands = agent, session, known, commands
        self.done: list[Stage] = []
        self.current: Stage | None = None
        self.ahead: list[Stage] = []

    def who(self, stage: Stage) -> str:
        return "orchestrator" if stage.kind == "check" else self.known[stage.who].title

    def runs(self, stage: Stage) -> str:
        return self.commands.get(stage.who, stage.who) if stage.kind == "check" else " ".join(self.known[stage.who].command)

    def label(self, stage: Stage) -> str:
        text = f"{stage.kind} → {self.who(stage)}" + (f": `{self.runs(stage)}`" if stage.kind == "check" else "")
        return text + (f" · {stage.outcome} · {fmt_duration(stage.seconds)}" if stage.outcome else "")

    async def started(self, stage: Stage, ahead: list[Stage]) -> None:
        self.current, self.ahead = stage, ahead
        log.info("workflow %s: stage %d %s -> %s (%s)", self.session.id[:8], stage.index, stage.kind, stage.who, self.runs(stage))
        self.session.log.write("stage", f"{stage.index} {stage.kind} -> {stage.who}: started")
        await self.agent.say(self.session.id, f"\n\n▶ **Stage {stage.index} · {stage.kind} → {self.who(stage)}** · `{self.runs(stage)}`\n\n")
        await self.agent.conn.session_update(
            self.session.id,
            ToolCallStart(
                tool_call_id=f"stage-{stage.index}",
                title=f"Stage {stage.index}: {stage.kind} → {self.who(stage)}",
                name=f"workflow_{stage.kind}",
                kind="other",
                status="in_progress",
                raw_input={"stage": stage.index, "kind": stage.kind, "who": stage.who, "runs": self.runs(stage)},
            ),
        )
        await self._plan()

    async def finished(self, stage: Stage) -> None:
        ok = stage.outcome in ("end_turn", "pass")
        log.info("workflow %s: stage %d %s -> %s: %s in %.1fs", self.session.id[:8], stage.index, stage.kind, stage.who, stage.outcome, stage.seconds)
        self.session.log.write("stage", f"{stage.index} {stage.kind} -> {stage.who}: {stage.outcome} in {fmt_duration(stage.seconds)}")
        await self.agent.say(
            self.session.id,
            f"\n\n{'✔' if ok else '✘'} **Stage {stage.index} · {stage.kind} → {self.who(stage)}**: {stage.outcome} in {fmt_duration(stage.seconds)}\n\n",
        )
        await self.agent.conn.session_update(
            self.session.id,
            ToolCallProgress(
                tool_call_id=f"stage-{stage.index}",
                status="completed" if ok else "failed",
                content=[_text(stage.detail or stage.outcome)],
                raw_output=stage.detail,
            ),
        )
        self.done.append(stage)
        self.current = None
        await self._plan()

    async def close(self) -> None:
        """The workflow is over: stages that were never reached leave the plan."""
        self.current, self.ahead = None, []
        await self._plan()

    async def _plan(self) -> None:
        entries = [PlanEntry(content=self.label(s), priority=_PRIORITY[s.kind], status="completed") for s in self.done]
        if self.current:
            entries.append(PlanEntry(content=self.label(self.current), priority=_PRIORITY[self.current.kind], status="in_progress"))
        entries += [PlanEntry(content=self.label(s), priority=_PRIORITY[s.kind], status="pending") for s in self.ahead]
        await self.agent.conn.session_update(self.session.id, AgentPlanUpdate(entries=entries))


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

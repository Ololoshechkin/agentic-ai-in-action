"""Orchestration: delegates, brokered permissions, child sessions and the implement → verify → repair workflow.

Claude Code and Codex are replaced by ``scripted_worker.py``, a real ACP agent
with scripted behaviour, so the tests exercise the actual protocol path.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from acp import PROTOCOL_VERSION
from acp.schema import AllowedOutcome, ClientCapabilities, Implementation, RequestPermissionResponse, SubagentCapabilities, TextContentBlock

from myagent.settings import SessionLog
from test_protocol import IDE, run, spawn

WORKER = str(Path(__file__).with_name("scripted_worker.py"))


class IDE3(IDE):
    """Records which session every update belongs to, and can advertise subagent support."""

    def __init__(self, decision: str = "allow_once", subagents: bool = True) -> None:
        super().__init__(decision)
        self.subagents = subagents
        self.sessions: list[tuple[str, object]] = []
        self.permission_sessions: list[str] = []

    async def session_update(self, session_id, update, **kwargs):
        self.sessions.append((session_id, update))
        await super().session_update(session_id, update)

    async def request_permission(self, session_id, tool_call, options, **kwargs):
        self.permission_sessions.append(session_id)
        return await super().request_permission(session_id, tool_call, options, **kwargs)

    async def handshake(self, conn, cwd: Path) -> str:
        caps = ClientCapabilities(subagents=SubagentCapabilities()) if self.subagents else ClientCapabilities()
        await conn.initialize(protocol_version=PROTOCOL_VERSION, client_capabilities=caps, client_info=Implementation(name="pytest-ide", version="0"))
        session = await conn.new_session(cwd=str(cwd), mcp_servers=[])
        return session.session_id


def workers(scenario: str, **extra: str) -> dict[str, str]:
    env = {
        "WORKER_SCENARIO": scenario,
        "MYAGENT_AGENT_CODEX": f"{sys.executable} {WORKER} codex",
        "MYAGENT_AGENT_CLAUDE": f"{sys.executable} {WORKER} claude",
        "MYAGENT_AGENT_SELF": f"{sys.executable} {WORKER} self",
    }
    env.update(extra)
    return env


def configure(cwd: Path, max_repairs: int = 2, reviewer: str | None = "self") -> None:
    (cwd / ".myagent").mkdir()
    (cwd / ".myagent/workflow.json").write_text(json.dumps({
        "implementer": "codex", "repairer": "claude", "reviewer": reviewer, "maxRepairs": max_repairs,
        "checks": [{"name": "result check", "command": 'test "$(cat result.txt)" = fixed', "timeout": 10}],
    }))


def stages(cwd: Path) -> list[str]:
    path = cwd / "stages.jsonl"
    return [json.loads(line)["worker"] for line in path.read_text().splitlines()] if path.exists() else []


def prompt(ide: IDE3, cwd: Path, text: str, scenario: str = "success", mode: str | None = None, **extra: str):
    async def go():
        async with spawn(ide, cwd, script=[{"echo": True}], **workers(scenario, **extra)) as (conn, _proc):
            sid = await ide.handshake(conn, cwd)
            if mode:
                await conn.set_session_mode(session_id=sid, mode_id=mode)
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text=text)])
            return sid, response.stop_reason

    return run(go())


def test_agents_command_lists_delegates(tmp_path):
    ide = IDE3()
    prompt(ide, tmp_path, "/agents")
    text = ide.text()
    assert all(f"`{a}`" in text for a in ("claude", "codex", "gemini", "self"))
    assert "scripted_worker.py codex" in text  # the override is visible


def test_delegate_shows_the_child_as_a_subagent_session(tmp_path):
    ide = IDE3(subagents=True)
    sid, stop = prompt(ide, tmp_path, "/delegate codex write the result", mode="brave")
    assert stop == "end_turn"
    announcements = [u for s, u in ide.sessions if s == sid and u.session_update == "subagent_update"]
    assert [a.state.state for a in announcements] == ["running", "idle"]
    child = announcements[0].session_id
    assert announcements[0].title == "Codex" and child.startswith(sid)
    child_updates = [u for s, u in ide.sessions if s == child]
    assert {u.session_update for u in child_updates} >= {"agent_message_chunk", "tool_call", "tool_call_update"}
    assert "codex: done (fixed)" in "".join(u.content.text for u in child_updates if u.session_update == "agent_message_chunk")
    assert "**Codex finished** (end_turn)" in ide.text()
    assert (tmp_path / "result.txt").read_text() == "fixed"


def test_delegate_is_flattened_for_clients_without_subagents(tmp_path):
    ide = IDE3(subagents=False)
    sid, _ = prompt(ide, tmp_path, "/delegate claude write the result", mode="brave")
    assert not [u for _, u in ide.sessions if u.session_update == "subagent_update"]
    assert {s for s, _ in ide.sessions} == {sid}  # everything lands in the parent session
    assert "**→ Claude Code**" in ide.text() and "claude: done (fixed)" in ide.text()
    starts = [u for u in ide.of("tool_call")]
    assert starts and starts[0].tool_call_id.endswith(":w1")  # the child's tool call, re-keyed


def test_child_permission_requests_are_brokered_to_the_ide(tmp_path):
    ide = IDE3(subagents=True)
    sid, _ = prompt(ide, tmp_path, "/delegate codex write the result", scenario="permission")  # build mode: ask the user
    assert ide.permissions == ["[Codex] Edit result.txt"]
    assert ide.permission_sessions[0].startswith(sid + ":codex:")  # asked under the child's session
    assert (tmp_path / "result.txt").read_text() == "fixed"

    denying = IDE3(decision="reject_once", subagents=False)
    other = tmp_path / "x"
    other.mkdir()
    prompt(denying, other, "/delegate codex write the result", scenario="permission")
    assert denying.permissions == ["[Codex] Edit result.txt"]
    assert "codex: edit denied" in denying.text()


def test_delegate_needs_build_or_brave(tmp_path):
    ide = IDE3()
    prompt(ide, tmp_path, "/delegate codex anything", mode="ask")
    assert "needs Build or Brave" in ide.text()
    assert stages(tmp_path) == []


def test_workflow_success_runs_implementer_checks_and_review(tmp_path):
    configure(tmp_path)
    ide = IDE3()
    _, stop = prompt(ide, tmp_path, "/workflow make result.txt say fixed", mode="brave")
    assert stop == "end_turn"
    assert stages(tmp_path) == ["codex", "self"]  # implement, then review; no repair needed
    assert "Configured checks passed and the review found no blockers" in ide.text()
    checks = [u for u in ide.of("tool_call") if u.name == "run_command"]
    assert len(checks) == 1 and 'cat result.txt' in checks[0].title


def test_workflow_routes_failures_to_the_repairer(tmp_path):
    configure(tmp_path)
    ide = IDE3()
    prompt(ide, tmp_path, "/workflow fix it", scenario="repair", mode="brave")
    assert stages(tmp_path) == ["codex", "claude", "self"]
    assert "Configured checks passed" in ide.text()
    assert "| repair | claude | end_turn |" in ide.text()


def test_workflow_stops_after_max_repairs(tmp_path):
    configure(tmp_path, max_repairs=1, reviewer=None)
    ide = IDE3()
    prompt(ide, tmp_path, "/workflow fix it", scenario="limit", mode="brave")
    assert stages(tmp_path) == ["codex", "claude"]
    assert "Not verified after 1 repair." in ide.text()


def test_workflow_asks_before_running_checks_in_build_mode(tmp_path):
    configure(tmp_path, reviewer=None)
    ide = IDE3(decision="reject_once")
    prompt(ide, tmp_path, "/workflow fix it")  # build mode: the check command needs approval, the IDE rejects it
    assert any(p.startswith("Run `test") for p in ide.permissions)
    assert "was not allowed to run" in ide.text()


def test_workflow_without_checks_asks_for_configuration(tmp_path):
    ide = IDE3()
    prompt(ide, tmp_path, "/workflow anything", mode="brave")
    assert "Configure checks first" in ide.text()
    assert stages(tmp_path) == []


def test_cancel_reaches_the_child(tmp_path):
    ide = IDE3()

    async def go():
        async with spawn(ide, tmp_path, script=[{"echo": True}], **workers("slow")) as (conn, _proc):
            sid = await ide.handshake(conn, tmp_path)
            await conn.set_session_mode(session_id=sid, mode_id="brave")
            turn = asyncio.create_task(conn.prompt(session_id=sid, prompt=[TextContentBlock(text="/delegate codex wait")]))
            for _ in range(50):  # until the child has been announced
                await asyncio.sleep(0.1)
                if any(u.session_update == "subagent_update" for _, u in ide.sessions):
                    break
            await conn.cancel(session_id=sid)
            response = await asyncio.wait_for(turn, 10)
            return response.stop_reason

    assert run(go()) == "cancelled"
    assert [a.state.state for _, a in ide.sessions if a.session_update == "subagent_update"] == ["running", "idle"]


def test_model_can_delegate_through_the_tool(tmp_path):
    ide = IDE3(subagents=True)
    script = [{"tool_calls": [{"name": "delegate", "arguments": {"agent": "codex", "task": "write the result"}}]}, {"text": "delegated"}]

    async def go():
        async with spawn(ide, tmp_path, script=script, **workers("success")) as (conn, _proc):
            sid = await ide.handshake(conn, tmp_path)
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="get codex to do it")])

    run(go())
    assert ide.permissions == ["Delegate to codex"]  # build mode asks before delegating
    done = [u for u in ide.of("tool_call_update") if u.status == "completed"]
    assert done and "Codex finished with end_turn" in done[-1].raw_output
    assert (tmp_path / "result.txt").read_text() == "fixed"


def test_workflow_reports_every_stage_to_the_ide(tmp_path):
    """Chat lines, tool-call cards, a plan, child-session titles and the journal all say which stage runs on which agent."""
    configure(tmp_path)
    ide = IDE3(subagents=True)
    sid, _ = prompt(ide, tmp_path, "/workflow fix it", scenario="repair", mode="brave")
    text = ide.text()
    assert "▶ **Stage 1 · implement → Codex** · `" in text and "✔ **Stage 1 · implement → Codex**: end_turn in " in text
    assert "▶ **Stage 2 · check → orchestrator** · `test " in text and "✘ **Stage 2 · check → orchestrator**: fail in " in text
    assert "✔ **Stage 3 · repair → Claude Code**: end_turn in " in text and "✔ **Stage 5 · review → My Agent**: pass in " in text

    cards = [u for u in ide.of("tool_call") if (u.name or "").startswith("workflow_")]
    assert [c.title for c in cards] == [
        "Stage 1: implement → Codex", "Stage 2: check → orchestrator", "Stage 3: repair → Claude Code",
        "Stage 4: check → orchestrator", "Stage 5: review → My Agent",
    ]
    ends = {u.tool_call_id: u.status for u in ide.of("tool_call_update") if u.tool_call_id.startswith("stage-")}
    assert ends == {"stage-1": "completed", "stage-2": "failed", "stage-3": "completed", "stage-4": "completed", "stage-5": "completed"}

    plans = ide.of("plan")
    assert [e.status for e in plans[0].entries] == ["in_progress", "pending", "pending"]  # implementing; check and review ahead
    assert [e.content.split(" ")[0] for e in plans[-1].entries] == ["implement", "check", "repair", "check", "review"]
    assert {e.status for e in plans[-1].entries} == {"completed"}

    titles = [u.title for s, u in ide.sessions if s == sid and u.session_update == "subagent_update" and u.title]
    assert titles == ["Codex: implement (stage 1)", "Claude Code: repair (stage 3)", "My Agent: review (stage 5)"]

    entries = SessionLog(tmp_path, sid).entries()
    assert [e["role"] for e in entries] == ["user", *["stage"] * 10, "assistant"]
    assert entries[1]["text"] == "1 implement -> codex: started"
    assert entries[4]["text"].startswith("2 check -> result check: fail in ")
    assert entries[-1]["text"].startswith("### Workflow: Configured checks passed")

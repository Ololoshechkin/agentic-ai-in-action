"""A scripted ACP worker that stands in for Claude Code or Codex in tests and rehearsals.

    python scripted_worker.py <id>        # id: codex, claude, self, …

Behaviour on a prompt depends on ``WORKER_SCENARIO``:

- ``success``    every worker writes ``result.txt`` = ``fixed``
- ``repair``     codex writes ``broken``, claude writes ``fixed``
- ``limit``      every worker writes ``broken``
- ``permission`` like success, but asks the client for permission first
- ``slow``       waits until cancelled

A prompt containing ``VERDICT`` is a review: the worker answers ``VERDICT: PASS``
(``VERDICT: FAIL`` with ``WORKER_REVIEW=fail``). Every prompt is appended to
``stages.jsonl`` in the working directory so tests can check the routing.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from acp import PROTOCOL_VERSION, Agent, run_agent
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    Implementation,
    InitializeResponse,
    NewSessionResponse,
    PermissionOption,
    PromptResponse,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)


class Worker(Agent):
    def __init__(self, worker_id: str) -> None:
        self.id = worker_id
        self.cwd = "."
        self.cancelled = asyncio.Event()

    def on_connect(self, conn) -> None:
        self.conn = conn

    async def initialize(self, protocol_version: int, **_: Any) -> InitializeResponse:
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(),
            agent_info=Implementation(name=f"worker-{self.id}", version="0"),
        )

    async def new_session(self, cwd: str, mcp_servers=None, **_: Any) -> NewSessionResponse:
        self.cwd = cwd
        (Path(cwd) / "sessions.jsonl").open("a").write(json.dumps({"worker": self.id, "mcp": [s.name for s in mcp_servers or []]}) + "\n")
        return NewSessionResponse(session_id=f"{self.id}-session")

    async def cancel(self, session_id: str, **_: Any) -> None:
        self.cancelled.set()

    async def prompt(self, session_id: str, prompt: list[Any], **_: Any) -> PromptResponse:
        text = "".join(getattr(b, "text", "") for b in prompt)
        scenario = os.environ.get("WORKER_SCENARIO", "success")
        with (Path(self.cwd) / "stages.jsonl").open("a") as log:
            log.write(json.dumps({"worker": self.id, "prompt": text[:160], "pid": os.getpid()}) + "\n")

        if "VERDICT" in text:
            verdict = "FAIL" if os.environ.get("WORKER_REVIEW") == "fail" else "PASS"
            await self.say(session_id, f"VERDICT: {verdict}\nReviewed by {self.id}.")
            return PromptResponse(stop_reason="end_turn")

        if scenario == "slow":
            self.cancelled.clear()
            try:
                await asyncio.wait_for(self.cancelled.wait(), 30)
            except asyncio.TimeoutError:
                pass
            return PromptResponse(stop_reason="cancelled")

        if scenario == "permission":
            response = await self.conn.request_permission(
                session_id,
                ToolCallUpdate(tool_call_id="edit-1", title="Edit result.txt", kind="edit"),
                [PermissionOption(option_id="yes", name="Allow", kind="allow_once"), PermissionOption(option_id="no", name="Reject", kind="reject_once")],
            )
            if response.outcome.outcome != "selected" or response.outcome.option_id != "yes":
                await self.say(session_id, f"{self.id}: edit denied, stopping")
                return PromptResponse(stop_reason="end_turn")

        content = "fixed"
        if scenario == "limit" or (scenario == "repair" and self.id == "codex"):
            content = "broken"
        await self.conn.session_update(session_id, ToolCallStart(tool_call_id="w1", title="Write result.txt", kind="edit", status="in_progress"))
        (Path(self.cwd) / "result.txt").write_text(content)
        await self.conn.session_update(session_id, ToolCallProgress(tool_call_id="w1", status="completed"))
        await self.say(session_id, f"{self.id}: done ({content})")
        return PromptResponse(stop_reason="end_turn")

    async def say(self, session_id: str, text: str) -> None:
        await self.conn.session_update(session_id, AgentMessageChunk(content=TextContentBlock(text=text)))


if __name__ == "__main__":
    asyncio.run(run_agent(Worker(sys.argv[1] if len(sys.argv) > 1 else "worker")))

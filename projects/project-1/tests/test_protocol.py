"""Protocol smoke tests: drive the agent exactly like an IDE would.

No API key needed - ``MYAGENT_PROVIDER=fake`` plays a script of model turns,
so the tests check the ACP behaviour (handshake, streamed updates, tool-call
cards, diffs, permissions, modes, cancellation), not the model.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from acp import PROTOCOL_VERSION, Client, spawn_agent_process
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    EmbeddedResourceContentBlock,
    Implementation,
    RequestPermissionResponse,
    TextContentBlock,
    TextResourceContents,
)

MODEL_ENV = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL", "GEMINI_API_KEY", "GEMINI_BASE_URL",
    "OLLAMA_BASE_URL", "MYAGENT_PROVIDER", "MYAGENT_MODEL", "MYAGENT_FAKE_SCRIPT",
)


class IDE(Client):
    """A minimal ACP client: records every update and answers permission requests."""

    def __init__(self, decision: str = "allow_once") -> None:
        self.decision = decision
        self.updates: list = []
        self.permissions: list[str] = []

    async def request_permission(self, session_id, tool_call, options, **kwargs):
        self.permissions.append(tool_call.title)
        option = next(o for o in options if o.kind == self.decision)
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id=option.option_id))

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append(update)

    def text(self) -> str:
        return "".join(u.content.text for u in self.of("agent_message_chunk"))

    def of(self, kind: str) -> list:
        return [u for u in self.updates if u.session_update == kind]


def spawn(ide: IDE, cwd: Path, script: list | None = None, **env: str):
    environment = {k: v for k, v in os.environ.items() if k not in MODEL_ENV}
    if script is not None:
        path = cwd / "script.json"
        path.write_text(json.dumps(script))
        environment.update(MYAGENT_PROVIDER="fake", MYAGENT_FAKE_SCRIPT=str(path))
    environment.update(env)
    return spawn_agent_process(ide, sys.executable, "-m", "myagent", env=environment, cwd=str(cwd))


async def handshake(conn, cwd: Path) -> str:
    init = await conn.initialize(
        protocol_version=PROTOCOL_VERSION,
        client_capabilities=ClientCapabilities(),
        client_info=Implementation(name="pytest-ide", version="0"),
    )
    assert init.protocol_version == PROTOCOL_VERSION
    assert init.agent_info.name == "my-agent"
    session = await conn.new_session(cwd=str(cwd), mcp_servers=[])
    assert session.modes.current_mode_id == "build"
    return session.session_id


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 90))


def test_tools_stream_as_tool_calls_with_diffs_and_permissions(tmp_path):
    script = [
        {"text": "Let me look around.", "tool_calls": [
            {"name": "list_files", "arguments": {}},
            {"name": "write_file", "arguments": {"path": "hello.txt", "content": "hello from my-agent\n"}},
        ]},
        {"text": "Now I verify.", "tool_calls": [{"name": "run_command", "arguments": {"command": "cat hello.txt"}}]},
        {"text": "Done: hello.txt is in place."},
    ]
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, script) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="Create hello.txt")])
            assert response.stop_reason == "end_turn"

    run(go())
    assert "Done: hello.txt" in ide.text()
    assert (tmp_path / "hello.txt").read_text() == "hello from my-agent\n"
    assert [u.kind for u in ide.of("tool_call")] == ["read", "edit", "execute"]
    statuses = [u.status for u in ide.of("tool_call_update")]
    assert statuses.count("completed") == 3 and "failed" not in statuses
    diffs = [c for u in ide.of("tool_call_update") for c in (u.content or []) if c.type == "diff"]
    assert len(diffs) == 1 and diffs[0].path.endswith("hello.txt") and diffs[0].old_text is None
    assert ide.permissions == ["Write hello.txt", "Run `cat hello.txt`"]  # reads never ask


def test_ask_mode_is_read_only(tmp_path):
    script = [{"tool_calls": [{"name": "write_file", "arguments": {"path": "x.txt", "content": "x"}}]}, {"text": "ok"}]
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, script) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            await conn.set_session_mode(session_id=sid, mode_id="ask")
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="write x")])
            assert response.stop_reason == "end_turn"

    run(go())
    assert ide.of("current_mode_update")[0].current_mode_id == "ask"
    assert not ide.permissions
    assert [u.status for u in ide.of("tool_call_update")] == ["failed"]
    assert not (tmp_path / "x.txt").exists()


def test_rejected_permission_is_reported_not_retried(tmp_path):
    script = [{"tool_calls": [{"name": "run_command", "arguments": {"command": "touch nope.txt"}}]}, {"text": "understood"}]
    ide = IDE(decision="reject_once")

    async def go():
        async with spawn(ide, tmp_path, script) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="touch it")])

    run(go())
    assert ide.permissions == ["Run `touch nope.txt`"]
    assert [u.status for u in ide.of("tool_call_update")] == ["failed"]
    assert not (tmp_path / "nope.txt").exists()
    assert "understood" in ide.text()


def test_cancel_stops_the_turn(tmp_path):
    script = [{"sleep": 30, "text": "too late"}]
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, script) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            turn = asyncio.create_task(conn.prompt(session_id=sid, prompt=[TextContentBlock(text="slow")]))
            await asyncio.sleep(0.5)
            await conn.cancel(session_id=sid)
            response = await asyncio.wait_for(turn, 5)
            assert response.stop_reason == "cancelled"
            # the session is still usable afterwards
            again = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="still there?")])
            assert again.stop_reason == "end_turn"

    run(go())
    assert "too late" not in ide.text()


def test_attached_context_reaches_the_model(tmp_path):
    ide = IDE()
    blocks = [
        TextContentBlock(text="Explain this"),
        EmbeddedResourceContentBlock(resource=TextResourceContents(uri="file:///tmp/demo.py", text="print(42)")),
    ]

    async def go():
        async with spawn(ide, tmp_path, script=[{"echo": True}]) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            await conn.prompt(session_id=sid, prompt=blocks)

    run(go())
    assert 'You said: Explain this' in ide.text()
    assert '<attached uri="file:///tmp/demo.py">' in ide.text() and "print(42)" in ide.text()


def test_without_a_model_the_agent_explains_itself(tmp_path):
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="hello")])
            assert response.stop_reason == "end_turn"

    run(go())
    assert "No model configured" in ide.text()


def test_settings_file_selects_the_model_without_env(tmp_path):
    (tmp_path / ".myagent").mkdir()
    (tmp_path / ".myagent" / "settings").write_text("# pick the model here\nprovider = fake\n")
    script_path = tmp_path / "script.json"
    script_path.write_text(json.dumps([{"echo": True}]))
    ide = IDE()

    async def go():
        # no MYAGENT_PROVIDER: the settings file alone selects the provider
        async with spawn(ide, tmp_path, MYAGENT_FAKE_SCRIPT=str(script_path)) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="hi")])

    run(go())
    assert "You said: hi" in ide.text()
    assert "No model configured" not in ide.text()


def test_editing_settings_switches_model_and_carries_the_conversation(tmp_path):
    settings = tmp_path / ".myagent" / "settings"
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, script=[{"echo": True}]) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="first question")])
            assert "Switched model" not in ide.text()
            settings.parent.mkdir()
            settings.write_text("provider = fake\nmodel = other\n")
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="second question")])
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="third question")])

    run(go())
    text = ide.text()
    assert text.count("Switched model to `fake` / `other`") == 1
    assert "<previous_conversation" in text and "user: first question" in text  # the new model saw the old turns
    assert text.count("<previous_conversation") == 1  # handed over once, not on every message


def test_unknown_provider_in_settings_is_reported(tmp_path):
    (tmp_path / ".myagent").mkdir()
    (tmp_path / ".myagent" / "settings").write_text("provider = nope\n")
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, script=[{"echo": True}]) as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="hi")])
            assert response.stop_reason == "end_turn"

    run(go())
    assert "Cannot select the model" in ide.text() and "'nope'" in ide.text()


def test_openai_compatible_providers_get_their_own_endpoint(monkeypatch):
    from myagent.llm import OpenAIChat, choose_model

    for k in MODEL_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    monkeypatch.setenv("GEMINI_API_KEY", "gm-key")

    assert choose_model({}) == ("openai", "gpt-5")
    assert choose_model({"provider": "gemini"}) == ("gemini", "gemini-2.5-pro")

    openai = OpenAIChat("sys", None, "openai")
    gemini = OpenAIChat("sys", None, "gemini")
    ollama = OpenAIChat("sys", "qwen3", "ollama")
    assert "api.openai.com" in str(openai.client.base_url) and openai.client.api_key == "sk-openai"
    assert "generativelanguage.googleapis.com" in str(gemini.client.base_url) and gemini.client.api_key == "gm-key"
    assert "localhost:11434" in str(ollama.client.base_url) and ollama.model == "qwen3"

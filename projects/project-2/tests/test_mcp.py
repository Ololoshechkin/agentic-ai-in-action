"""IDE tools: the MCP servers passed with session/new become tools of the model."""

from __future__ import annotations

import sys
from pathlib import Path

from acp.schema import McpServerStdio, TextContentBlock

from myagent.mcp_tools import model_name, tool_kind
from test_protocol import IDE, handshake, run, spawn

TOY = str(Path(__file__).with_name("toy_mcp_server.py"))


def test_tool_names_and_kinds():
    assert model_name("jetbrains_air_ide", "xdebug_get_stack") == "jetbrains_air_ide__xdebug_get_stack"
    assert len(model_name("a" * 70, "b")) == 64
    assert tool_kind("find_usages") == "search"
    assert tool_kind("get_run_configurations") == "read"
    assert tool_kind("xdebug_start_debugger_session") == "execute"
    assert tool_kind("execute_tool") == "execute"
    assert tool_kind("something_else") == "other"


def test_mcp_tools_are_mounted_and_called(tmp_path):
    ide = IDE()
    servers = [McpServerStdio(name="ide", command=sys.executable, args=[TOY], env=[])]
    script = [
        {"text": "Checking usages.", "tool_calls": [{"name": "ide__find_usages", "arguments": {"symbol": "parse"}}]},
        {"tool_calls": [{"name": "ide__run_configuration", "arguments": {"name": "tests"}}]},
        {"text": "done"},
    ]

    async def go():
        async with spawn(ide, tmp_path, script=script) as (conn, _proc):
            sid = await handshake(conn, tmp_path, mcp_servers=servers)
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="/skills")])
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="where is parse used?")])
            assert response.stop_reason == "end_turn"

    run(go())
    assert "`ide`: find_usages, run_configuration" in ide.text()  # listed by /skills
    starts = ide.of("tool_call")
    assert [(s.name, s.kind, s.title) for s in starts] == [
        ("ide__find_usages", "search", "ide: find_usages"),
        ("ide__run_configuration", "execute", "ide: run_configuration"),
    ]
    completed = [u for u in ide.of("tool_call_update") if u.status == "completed"]
    assert "3 usages of parse" in completed[0].raw_output
    assert "[tests] exit code 0" in completed[1].raw_output
    assert ide.permissions == ["ide: run_configuration"]  # execute-kind IDE tools ask, read-kind ones do not


def test_unreachable_mcp_server_is_skipped_not_fatal(tmp_path):
    ide = IDE()
    servers = [McpServerStdio(name="broken", command="/definitely/not/a/program", args=[], env=[])]

    async def go():
        async with spawn(ide, tmp_path, script=[{"echo": True}]) as (conn, _proc):
            sid = await handshake(conn, tmp_path, mcp_servers=servers)
            response = await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="hi")])
            assert response.stop_reason == "end_turn"

    run(go())
    assert "You said: hi" in ide.text()

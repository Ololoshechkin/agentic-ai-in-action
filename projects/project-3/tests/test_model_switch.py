"""Switching models mid-chat: ``.myagent/model.json`` is re-read every turn and
the new model gets the conversation from the session log."""

from __future__ import annotations

import json

from acp.schema import TextContentBlock

from myagent.settings import ModelSettings, SessionLog, load_settings, parse_model_command, save_settings
from test_protocol import IDE, handshake, run, spawn


def say(conn, sid, text):
    return conn.prompt(session_id=sid, prompt=[TextContentBlock(text=text)])


def test_model_command_switches_and_carries_history(tmp_path):
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, MYAGENT_PROVIDER="fake") as (conn, _proc):  # no script: every turn echoes
            sid = await handshake(conn, tmp_path)
            await say(conn, sid, "remember the word pineapple")
            assert "<previous_conversation" not in ide.text()
            await say(conn, sid, "/model fake second-brain high")
            await say(conn, sid, "what was the word?")
            await say(conn, sid, "and now?")  # history is handed over once, not every turn
            return sid

    sid = run(go())
    text = ide.text()
    assert "→ **fake/second-brain · effort high**" in text
    assert json.loads((tmp_path / ".myagent/model.json").read_text()) == {"provider": "fake", "model": "second-brain", "effort": "high"}
    after = text.split("what was the word?", 1)[0]
    assert "<previous_conversation" in after and "remember the word pineapple" in after
    assert text.count("<previous_conversation") == 1
    roles = [e["role"] for e in SessionLog(tmp_path, sid).entries()]
    assert roles == ["user", "assistant", "switch", "user", "assistant", "user", "assistant"]


def test_editing_the_file_switches_on_the_next_turn(tmp_path):
    ide = IDE()

    async def go():
        async with spawn(ide, tmp_path, MYAGENT_PROVIDER="fake") as (conn, _proc):
            sid = await handshake(conn, tmp_path)
            await say(conn, sid, "first")
            save_settings(tmp_path, ModelSettings("fake", "edited-by-hand"))
            await say(conn, sid, "second")
            await say(conn, sid, "/model")
            await say(conn, sid, "/model nonsense")

    run(go())
    text = ide.text()
    assert "→ **fake/edited-by-hand**" in text
    assert "**Model:** fake/edited-by-hand" in text
    assert "Unknown provider `nonsense`" in text


def test_file_wins_over_env_without_leaking_the_env_model(tmp_path, monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL", "MYAGENT_PROVIDER", "MYAGENT_EFFORT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("MYAGENT_MODEL", "claude-opus-5-5")
    assert load_settings(tmp_path) == ModelSettings("anthropic", "claude-opus-5-5")

    save_settings(tmp_path, ModelSettings("openai"))
    assert load_settings(tmp_path) == ModelSettings("openai", "gpt-5")  # not the Claude id from the env

    (tmp_path / ".myagent/model.json").write_text("{broken")
    assert load_settings(tmp_path).provider == "anthropic"  # a broken file falls back to the environment


def test_parse_model_command():
    current = ModelSettings("anthropic", "claude-opus-5-5", "medium")
    assert parse_model_command("openai gpt-sol", current) == ModelSettings("openai", "gpt-sol", "medium")
    assert parse_model_command("effort high", current) == ModelSettings("anthropic", "claude-opus-5-5", "high")
    assert parse_model_command("ollama", current) == ModelSettings("ollama", None, "medium")
    assert isinstance(parse_model_command("openai gpt-sol medium-rare", current), str)
    assert isinstance(parse_model_command("", current), str)

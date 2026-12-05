"""Delegate commands: env override > adapter binary on PATH > the IDE's cached copy > npx."""

from __future__ import annotations

import os
from pathlib import Path

from myagent import orchestra


def fake_home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.delenv("MYAGENT_AGENT_CODEX", raising=False)
    return home


def test_npx_when_nothing_is_installed(tmp_path, monkeypatch):
    fake_home(tmp_path, monkeypatch)
    assert orchestra.specs()["codex"].command == ("npx", "-y", "@agentclientprotocol/codex-acp")


def test_newest_ide_cached_adapter_wins_over_npx(tmp_path, monkeypatch):
    home = fake_home(tmp_path, monkeypatch)
    for version in ("2.5.0", "2.13.0", "2.9.1"):
        binary = home / f"Library/Caches/JetBrains/IntelliJIdea2026.3/acp-agents/codex-acp/{version}/node_modules/.bin/codex-acp"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
    assert orchestra.specs()["codex"].command == (str(home / "Library/Caches/JetBrains/IntelliJIdea2026.3/acp-agents/codex-acp/2.13.0/node_modules/.bin/codex-acp"),)


def test_path_and_env_override_win(tmp_path, monkeypatch):
    home = fake_home(tmp_path, monkeypatch)
    cached = home / "Library/Caches/JetBrains/X/acp-agents/codex-acp/2.13.0/node_modules/.bin/codex-acp"
    cached.parent.mkdir(parents=True)
    cached.write_text("")
    on_path = tmp_path / "bin" / "codex-acp"
    on_path.parent.mkdir()
    on_path.write_text("#!/bin/sh\n")
    on_path.chmod(0o755)
    monkeypatch.setenv("PATH", str(on_path.parent))
    assert orchestra.specs()["codex"].command == (str(on_path),)
    monkeypatch.setenv("MYAGENT_AGENT_CODEX", "python worker.py codex")
    assert orchestra.specs()["codex"].command == ("python", "worker.py", "codex")

"""Skills: discovery precedence, frontmatter parsing, and how they show up over ACP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from acp.schema import TextContentBlock

from myagent.skills import body, discover, parse_frontmatter
from test_protocol import IDE, handshake, run, spawn

IJ_DEBUGGER = """---
name: ij-debugger
description: Debugger-first runtime root-cause analysis for JVM code in IntelliJ IDEA.
  Use when runtime state or control-flow evidence is needed.
---
# IntelliJ IDEA Debugger Skill
Logpoints first. Drain events. Map every line back to source.
"""


def make_skill(root: Path, name: str, description: str, text: str = "Do the thing.") -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n{text}\n")
    return directory


def test_project_skill_overrides_user_and_extra(tmp_path, monkeypatch):
    home, project, ide = tmp_path / "home", tmp_path / "project", tmp_path / "ide-views"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MYAGENT_SKILL_DIRS", raising=False)
    make_skill(home / ".claude/skills", "deploy", "User version")
    make_skill(project / ".claude/skills", "deploy", "Project version")
    make_skill(project / ".agents/skills", "review", "Review a diff")
    (ide / ".claude/skills/ij-debugger").mkdir(parents=True)
    (ide / ".claude/skills/ij-debugger/SKILL.md").write_text(IJ_DEBUGGER)

    skills = {s.name: s for s in discover(project, [str(ide)])}

    assert set(skills) == {"deploy", "review", "ij-debugger"}
    assert skills["deploy"].description == "Project version"  # project beats user
    assert skills["deploy"].source == "project"
    assert skills["ij-debugger"].source == "extra"
    assert skills["ij-debugger"].description.startswith("Debugger-first")  # folded multi-line value
    assert "Logpoints first" in body(skills["ij-debugger"]) and "---" not in body(skills["ij-debugger"])


def test_frontmatter_parsing_is_forgiving():
    meta = parse_frontmatter('---\nname: "quoted"\ndescription: first line\n  continued here\nextra: ignored\n---\nbody')
    assert meta == {"name": "quoted", "description": "first line continued here", "extra": "ignored"}
    assert parse_frontmatter("no frontmatter at all") == {}


def test_skills_are_advertised_and_invoked_over_acp(tmp_path, monkeypatch):
    project, ide = tmp_path / "project", tmp_path / "ide-views"
    project.mkdir()
    make_skill(project / ".claude/skills", "deploy", "Deploy the service", "Step 1: run the deploy script.")
    (ide / ".agents/skills/ij-debugger").mkdir(parents=True)
    (ide / ".agents/skills/ij-debugger/SKILL.md").write_text(IJ_DEBUGGER)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    recorder = IDE()

    async def go():
        async with spawn(recorder, project, script=[{"echo": True}, {"echo": True}]) as (conn, _proc):
            sid = await handshake(conn, project, additionalRoots=[str(ide)])
            await asyncio.sleep(0.5)  # the commands update follows the session/new response
            commands = {c.name: c for c in recorder.of("available_commands_update")[-1].available_commands}
            assert {"skills", "reload", "deploy", "ij-debugger"} <= set(commands)
            assert commands["ij-debugger"].input.root.hint
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="/skills")])
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="/deploy to staging")])

    run(go())
    text = recorder.text()
    assert "`/deploy`" in text and "`/ij-debugger`" in text  # the /skills overview
    assert "You said: to staging" in text  # the model saw the user's words...
    assert "Step 1: run the deploy script." in text  # ...and the skill body, injected by the agent


def test_model_can_load_a_skill_itself(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    make_skill(project / ".claude/skills", "release", "Cut a release", "Bump the version, tag, push.")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    recorder = IDE()
    script = [{"tool_calls": [{"name": "load_skill", "arguments": {"name": "release"}}]}, {"text": "loaded"}]

    async def go():
        async with spawn(recorder, project, script=script) as (conn, _proc):
            sid = await handshake(conn, project)
            await conn.prompt(session_id=sid, prompt=[TextContentBlock(text="release please")])

    run(go())
    start = recorder.of("tool_call")[0]
    assert start.name == "load_skill" and start.kind == "read" and start.locations[0].path.endswith("release/SKILL.md")
    done = recorder.of("tool_call_update")[-1]
    assert done.status == "completed" and "Bump the version" in done.raw_output
    assert not recorder.permissions


def test_skill_reference_files_are_readable_but_never_writable(tmp_path):
    from myagent.tools import Workspace

    project = tmp_path / "project"
    project.mkdir()
    skill_dir = make_skill(tmp_path / "ide-skills", "ij-debugger", "Debugger-first analysis.")
    reference = skill_dir / "reference" / "tools.md"
    reference.parent.mkdir()
    reference.write_text("# tools")

    ws = Workspace(project.resolve(), readable_roots={skill_dir.resolve()})
    assert ws.resolve(str(reference)) == reference.resolve()
    with pytest.raises(ValueError):
        ws.resolve(str(reference), writing=True)
    with pytest.raises(ValueError):
        ws.resolve(str(tmp_path / "ide-skills" / "elsewhere.md"))

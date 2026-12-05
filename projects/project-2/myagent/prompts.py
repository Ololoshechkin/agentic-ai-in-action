"""The system prompt. Kept in one place so the live demo can tweak it."""

from __future__ import annotations

import datetime as _dt
import platform

from . import AGENT_TITLE


def system_prompt(cwd: str, skills_catalog: str = "", ide_tools: list[str] | None = None) -> str:
    text = f"""You are {AGENT_TITLE}, a coding agent working inside the user's IDE through the Agent Client Protocol.

Workspace root: {cwd} - relative paths resolve there and you may not leave it.
Platform: {platform.system()} {platform.machine()}. Today: {_dt.date.today().isoformat()}.

How to work:
- Explore before you change: list_files and search are cheap; read a file before you edit it.
- Make minimal, focused changes with write_file and keep the user's style.
- Verify when you can (run_command for tests or builds) and report exit codes honestly.
- The IDE may ask the user to approve edits and commands. If an action is rejected, adapt instead of retrying it.
- Answer in concise Markdown. Refer to code as `path:line`. Do not repeat file contents you just wrote.
"""
    if ide_tools:
        text += f"""
IDE tools: the IDE shares {len(ide_tools)} tools through MCP ({', '.join(ide_tools[:12])}{'…' if len(ide_tools) > 12 else ''}).
Prefer them over grep and guessing for symbols, usages, refactorings, inspections, run configurations and debugging:
they give resolved answers in one call.
"""
    if skills_catalog:
        text += f"\n{skills_catalog}\n"
    return text


NO_MODEL_MESSAGE = """**No model configured.**

Set one of these in the agent's environment (for IntelliJ IDEA: the `env` block of `~/.jetbrains/acp.json`):

- `ANTHROPIC_API_KEY` - Claude via the Anthropic SDK (default model `claude-opus-5-5`)
- `OPENAI_API_KEY` (+ optional `OPENAI_BASE_URL`) - OpenAI or any OpenAI-compatible endpoint
- `MYAGENT_PROVIDER=fake` - a scripted model for tests and offline rehearsals

Optional: `MYAGENT_MODEL` to pick the model, `MYAGENT_PROVIDER` to force a provider.
"""

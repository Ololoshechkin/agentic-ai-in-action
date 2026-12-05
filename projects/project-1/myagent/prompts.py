"""The system prompt. Kept in one place so the live demo can tweak it."""

from __future__ import annotations

import datetime as _dt
import platform

from . import AGENT_TITLE
from .settings import SETTINGS_FILE


def system_prompt(cwd: str, provider: str | None = None, model: str | None = None) -> str:
    return f"""You are {AGENT_TITLE}, a coding agent working inside the user's IDE through the Agent Client Protocol.

Workspace root: {cwd} - relative paths resolve there and you may not leave it.
Platform: {platform.system()} {platform.machine()}. Today: {_dt.date.today().isoformat()}.

How to work:
- Explore before you change: list_files and search are cheap; read a file before you edit it.
- Make minimal, focused changes with write_file and keep the user's style.
- Verify when you can (run_command for tests or builds) and report exit codes honestly.
- The IDE may ask the user to approve edits and commands. If an action is rejected, adapt instead of retrying it.
- Answer in concise Markdown. Refer to code as `path:line`. Do not repeat file contents you just wrote.

Your model: provider `{provider}`, model `{model}`.
When the user asks to switch the model or provider, edit `{SETTINGS_FILE}` in the workspace root with write_file
(read it first if it exists and keep its other lines). Format, one `key = value` per line, `#` for comments:
    provider = anthropic | openai | gemini | ollama | fake
    model = <model id, e.g. claude-opus-5-5, gpt-5, gemini-2.5-pro; omit for the provider's default>
The switch takes effect from the user's next message; the conversation so far is handed to the new model.
API keys come from the agent's environment: ANTHROPIC_API_KEY, OPENAI_API_KEY (+ OPENAI_BASE_URL for a gateway),
GEMINI_API_KEY; Ollama needs none (OLLAMA_BASE_URL, default http://localhost:11434/v1). Never write keys into the settings file.
"""


NO_MODEL_MESSAGE = f"""**No model configured.**

Set one of these in the agent's environment (for IntelliJ IDEA: the `env` block of `~/.jetbrains/acp.json`):

- `ANTHROPIC_API_KEY` - Claude via the Anthropic SDK (default model `claude-opus-5-5`)
- `OPENAI_API_KEY` (+ optional `OPENAI_BASE_URL`) - OpenAI or any OpenAI-compatible endpoint
- `GEMINI_API_KEY` - Gemini through its OpenAI-compatible endpoint
- `MYAGENT_PROVIDER=ollama` - a local Ollama server, no key needed
- `MYAGENT_PROVIDER=fake` - a scripted model for tests and offline rehearsals

Optional: `MYAGENT_MODEL` to pick the model, `MYAGENT_PROVIDER` to force a provider,
or a `{SETTINGS_FILE}` file in the workspace with `provider = ...` and `model = ...` lines.
"""

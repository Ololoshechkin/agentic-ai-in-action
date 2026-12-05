"""Switch models from inside a chat, keeping the conversation.

Two small files in the workspace:

- ``.myagent/model.json`` - which model answers::

      {"provider": "openai", "model": "gpt-5", "effort": "medium"}

  It is re-read at the start of every prompt turn, so editing it (by hand, by
  the agent, or with ``/model``) switches the model on the next turn. Missing
  keys fall back to the environment (``MYAGENT_PROVIDER``, ``MYAGENT_MODEL``,
  ``MYAGENT_EFFORT``, API keys).

- ``.myagent/sessions/<session id>.log`` - a JSON-lines transcript of the
  session. When the provider or model changes, the new model has no memory of
  the old one's conversation, so the log is rendered as text and handed to it
  together with the next user message.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

PROVIDERS = ("anthropic", "openai", "gemini", "ollama", "fake")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "gpt-5"}

HISTORY_CHARS = 60_000  # how much of the old conversation a new model gets
TOOL_RESULT_CHARS = 1_000


@dataclass(frozen=True)
class ModelSettings:
    provider: str | None
    model: str | None = None
    effort: str | None = None

    def label(self) -> str:
        if not self.provider:
            return "no model"
        return f"{self.provider}/{self.model or 'default'}" + (f" · effort {self.effort}" if self.effort else "")


def settings_path(cwd: str | Path) -> Path:
    return Path(cwd) / ".myagent" / "model.json"


def env_provider() -> str | None:
    provider = os.environ.get("MYAGENT_PROVIDER")
    if provider:
        return provider
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI_BASE_URL"):
        return "openai"
    return None


def read_file_settings(cwd: str | Path) -> dict[str, Any]:
    path = settings_path(cwd)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning("ignoring %s: %s", path, e)
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(cwd: str | Path) -> ModelSettings:
    """``.myagent/model.json`` first, then the environment."""
    data = read_file_settings(cwd)
    from_env = env_provider()
    provider = data.get("provider") or from_env
    provider = provider.strip().lower() if isinstance(provider, str) else None
    model = data.get("model")
    if not model:
        # MYAGENT_MODEL was chosen for the environment's provider; do not send a Claude id to OpenAI.
        model = os.environ.get("MYAGENT_MODEL") if provider == from_env else None
        model = model or DEFAULT_MODELS.get(provider or "")
    effort = data.get("effort") or os.environ.get("MYAGENT_EFFORT") or None
    return ModelSettings(provider, model or None, effort)


def save_settings(cwd: str | Path, settings: ModelSettings) -> Path:
    path = settings_path(cwd)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in asdict(settings).items() if v}
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def parse_model_command(rest: str, current: ModelSettings) -> ModelSettings | str:
    """``/model <provider> [model] [effort]`` or ``/model effort <level>``; returns an error string on bad input."""
    words = rest.split()
    if not words:
        return "Usage: `/model <provider> [model] [effort]` or `/model effort <level>`"
    if words[0].lower() == "effort":
        if len(words) != 2 or words[1].lower() not in EFFORTS:
            return f"Usage: `/model effort <{'|'.join(EFFORTS)}>`"
        return ModelSettings(current.provider, current.model, words[1].lower())
    provider = words[0].lower()
    if provider not in PROVIDERS:
        return f"Unknown provider `{words[0]}`; use one of: {', '.join(PROVIDERS)}."
    if len(words) > 3:
        return "Usage: `/model <provider> [model] [effort]`"
    model = words[1] if len(words) > 1 else DEFAULT_MODELS.get(provider)
    effort = words[2].lower() if len(words) > 2 else current.effort
    if effort and effort not in EFFORTS:
        return f"Unknown effort `{effort}`; use one of: {', '.join(EFFORTS)}."
    return ModelSettings(provider, model, effort)


class SessionLog:
    """Append-only JSON-lines transcript of one session, tagged with the model that produced each entry."""

    def __init__(self, cwd: str | Path, session_id: str) -> None:
        self.path = Path(cwd) / ".myagent" / "sessions" / f"{session_id}.log"

    def write(self, role: str, text: str, settings: ModelSettings | None = None, **extra: Any) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "role": role, "text": text, **extra}
        if settings and settings.provider:
            entry["model"] = f"{settings.provider}/{settings.model or 'default'}"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as e:  # a log must never break the chat
            log.warning("cannot write session log %s: %s", self.path, e)

    def entries(self) -> list[dict[str, Any]]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def render(self, limit: int = HISTORY_CHARS) -> str:
        """The transcript as plain text for another model; keeps the most recent part if it is too long."""
        lines: list[str] = []
        for e in self.entries():
            role, text = e.get("role", "?"), str(e.get("text", ""))
            if role in ("tool_call", "tool_result") and len(text) > TOOL_RESULT_CHARS:
                text = text[:TOOL_RESULT_CHARS] + " …(truncated)"
            who = f"{role} ({e['model']})" if role == "assistant" and e.get("model") else role
            lines.append(f"[{who}] {text}")
        text = "\n".join(lines)
        if len(text) > limit:
            text = "…(earlier part omitted)\n" + text[-limit:]
        return text


def with_history(history: str, log_path: Path, previous: ModelSettings, text: str) -> str:
    """Prefix the user's message with the conversation the previous model had."""
    return (
        f'<previous_conversation model="{previous.label()}" log="{log_path}">\n'
        "Earlier in this session the user talked to you through a different model. "
        "This is the transcript from the session log; treat it as your own memory of the conversation.\n\n"
        f"{history}\n</previous_conversation>\n\n{text}"
    )

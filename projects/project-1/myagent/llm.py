"""The model side of the agent, behind one small interface.

``agent.py`` only knows about :class:`Chat`: add the user's message, ask for
the next :class:`Turn` (streamed text plus tool calls), run the tools, feed the
results back. Which model answers is a deployment detail: Claude through the
Anthropic SDK, anything OpenAI-compatible (OpenAI, Gemini, Ollama, a company
gateway) or a scripted fake for tests. No vendor leaks into the agent loop -
that is the "no lock-in across models" half of the talk.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Protocol

log = logging.getLogger(__name__)

OnText = Callable[[str], Awaitable[None]]
StopReason = Literal["end_turn", "max_tokens", "refusal"]


@dataclass
class ToolSpec:
    """A tool as the model sees it: a name, a description and a JSON schema."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Turn:
    """What the model produced in one step."""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: StopReason = "end_turn"


class Chat(Protocol):
    """One conversation with one model."""

    def add_user(self, text: str) -> None: ...

    def add_tool_results(self, results: list[ToolResult]) -> None: ...

    async def step(self, tools: list[ToolSpec], on_text: OnText) -> Turn: ...


# ---------------------------------------------------------------------------
# Anthropic (Claude)
# ---------------------------------------------------------------------------


class AnthropicChat:
    """Claude through the official SDK, streamed.

    Thinking is always on for the current models; depth is controlled with
    ``output_config.effort``. Thinking blocks come back in ``final.content``
    and are passed back unchanged on the next request, as the API requires.
    """

    def __init__(self, system: str, model: str | None = None) -> None:
        import anthropic

        self.client = anthropic.AsyncAnthropic()
        self.model = model or os.environ.get("MYAGENT_MODEL", "claude-opus-5-5")
        self.effort = os.environ.get("MYAGENT_EFFORT", "medium")
        self.system = system
        self.messages: list[dict[str, Any]] = []

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": [{"type": "text", "text": text}]})

    def add_tool_results(self, results: list[ToolResult]) -> None:
        # All results of one step go back in one user message.
        self.messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error}
                    for r in results
                ],
            }
        )

    async def step(self, tools: list[ToolSpec], on_text: OnText) -> Turn:
        spec = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools]
        while True:
            async with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=32000,
                system=self.system,
                tools=spec,
                messages=self.messages,
                output_config={"effort": self.effort},
                # On a safety decline the API retries on a substitute model instead of stopping.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                async for chunk in stream.text_stream:
                    await on_text(chunk)
                final = await stream.get_final_message()

            self.messages.append({"role": "assistant", "content": final.content})
            if final.stop_reason == "pause_turn":  # a server-side tool paused the turn: just continue it
                continue

            text = "".join(b.text for b in final.content if b.type == "text")
            if final.stop_reason == "max_tokens":
                return Turn(text, [], "max_tokens")  # tool inputs may be truncated: do not run them
            if final.stop_reason == "refusal":
                return Turn(text, [], "refusal")
            calls = [
                ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else {})
                for b in final.content
                if b.type == "tool_use"
            ]
            return Turn(text, calls, "end_turn")


# ---------------------------------------------------------------------------
# OpenAI-compatible (OpenAI, Gemini, Ollama, gateways)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Endpoint:
    """Where an OpenAI-compatible provider lives and which env vars configure it."""

    key_env: str | None  # API key variable; None = no key needed
    url_env: str  # base-URL override variable
    default_url: str | None  # None = the OpenAI SDK default (api.openai.com)
    default_model: str


ENDPOINTS: dict[str, Endpoint] = {
    "openai": Endpoint("OPENAI_API_KEY", "OPENAI_BASE_URL", None, "gpt-5"),
    "gemini": Endpoint("GEMINI_API_KEY", "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-2.5-pro"),
    "ollama": Endpoint(None, "OLLAMA_BASE_URL", "http://localhost:11434/v1", "llama3.1"),
}


class OpenAIChat:
    """Any OpenAI-compatible chat-completions endpoint, streamed.

    ``provider`` picks the endpoint from :data:`ENDPOINTS` (OpenAI, Gemini,
    Ollama); ``OPENAI_BASE_URL`` points the ``openai`` provider at a gateway.
    """

    def __init__(self, system: str, model: str | None = None, provider: str = "openai") -> None:
        from openai import AsyncOpenAI

        endpoint = ENDPOINTS[provider]
        self.client = AsyncOpenAI(
            api_key=(os.environ.get(endpoint.key_env) if endpoint.key_env else None) or "not-needed",
            base_url=os.environ.get(endpoint.url_env) or endpoint.default_url,
        )
        self.model = model or os.environ.get("MYAGENT_MODEL", endpoint.default_model)
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": system}]

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for r in results:
            self.messages.append({"role": "tool", "tool_call_id": r.call_id, "content": r.content})

    async def step(self, tools: list[ToolSpec], on_text: OnText) -> Turn:
        spec = [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in tools
        ]
        stream = await self.client.chat.completions.create(
            model=self.model, messages=self.messages, tools=spec or None, stream=True
        )
        text, finish = "", None
        partial: dict[int, dict[str, str]] = {}
        async for chunk in stream:
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if delta.content:
                text += delta.content
                await on_text(delta.content)
            for tc in delta.tool_calls or []:
                slot = partial.setdefault(tc.index or 0, {"id": "", "name": "", "args": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function and tc.function.name:
                    slot["name"] = tc.function.name
                if tc.function and tc.function.arguments:
                    slot["args"] += tc.function.arguments
            finish = choice.finish_reason or finish

        calls: list[ToolCall] = []
        for i, slot in sorted(partial.items()):
            try:
                args = json.loads(slot["args"] or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(slot["id"] or f"call_{i}", slot["name"], args if isinstance(args, dict) else {}))

        assistant: dict[str, Any] = {"role": "assistant", "content": text or None}
        if calls:
            assistant["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                for c in calls
            ]
        self.messages.append(assistant)

        if finish == "length":
            return Turn(text, [], "max_tokens")
        if finish == "content_filter":
            return Turn(text, [], "refusal")
        return Turn(text, calls, "end_turn")


# ---------------------------------------------------------------------------
# Scripted model for tests and offline rehearsals
# ---------------------------------------------------------------------------


class FakeChat:
    """Plays a script instead of calling a model.

    ``MYAGENT_FAKE_SCRIPT`` points at a JSON list of turns, consumed in order::

        [{"text": "Looking around.", "tool_calls": [{"name": "list_files", "arguments": {}}]},
         {"sleep": 5},
         {"echo": true}]

    ``text`` is streamed in chunks, ``tool_calls`` are executed by the agent,
    ``sleep`` waits (handy to test cancellation), ``echo`` repeats the last
    user message. Without a script every turn echoes.
    """

    def __init__(self, system: str, model: str | None = None) -> None:
        path = os.environ.get("MYAGENT_FAKE_SCRIPT")
        with open(path, encoding="utf-8") if path else _NoFile() as f:
            self.turns: list[dict[str, Any]] = json.load(f) if f else [{"echo": True}]
        self.last_user = ""
        self.transcript: list[tuple[str, Any]] = []

    def add_user(self, text: str) -> None:
        self.last_user = text
        self.transcript.append(("user", text))

    def add_tool_results(self, results: list[ToolResult]) -> None:
        self.transcript.append(("tool_results", [(r.call_id, r.is_error, r.content[:200]) for r in results]))

    async def step(self, tools: list[ToolSpec], on_text: OnText) -> Turn:
        turn = self.turns.pop(0) if self.turns else {"text": "(script finished)"}
        if "sleep" in turn:
            await asyncio.sleep(float(turn["sleep"]))
        text = turn.get("text", "")
        if turn.get("echo"):
            text = f"You said: {self.last_user.strip()}"
        for i in range(0, len(text), 24):  # stream in small chunks, like a real model
            await on_text(text[i : i + 24])
        calls = [
            ToolCall(f"call_{len(self.transcript)}_{n}", c["name"], dict(c.get("arguments", {})))
            for n, c in enumerate(turn.get("tool_calls", []))
        ]
        return Turn(text, calls, turn.get("stop", "end_turn"))


class _NoFile:
    """Context manager standing in for a missing script file."""

    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


# ---------------------------------------------------------------------------
# Provider selection
# ---------------------------------------------------------------------------


PROVIDERS = ("anthropic", "openai", "gemini", "ollama", "fake")


def env_provider() -> str | None:
    """The provider the environment asks for, or auto-detected from the API keys."""
    provider = os.environ.get("MYAGENT_PROVIDER")
    if provider:
        return provider.lower()
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI_BASE_URL"):
        return "openai"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return None


def default_model(provider: str) -> str:
    if provider in ENDPOINTS:
        return ENDPOINTS[provider].default_model
    return {"anthropic": "claude-opus-5-5", "fake": "script"}.get(provider, "gpt-5")


def choose_model(settings: dict[str, str]) -> tuple[str | None, str | None]:
    """Resolve ``(provider, model)``: the settings file wins over the environment.

    ``MYAGENT_MODEL`` only applies to the provider the environment selected, so
    switching provider in the settings never sends a Claude model id to OpenAI.
    """
    from_env = env_provider()
    provider = settings.get("provider") or from_env
    if provider is None:
        return None, None
    model = settings.get("model")
    if not model and provider == from_env:
        model = os.environ.get("MYAGENT_MODEL")
    return provider, model or default_model(provider)


def make_chat(system: str, provider: str | None, model: str | None) -> Chat | None:
    """Build a chat for ``provider``; ``None`` means nothing is configured."""
    log.info("model provider: %s, model: %s", provider or "none", model or "-")
    if provider is None:
        return None
    if provider == "anthropic":
        return AnthropicChat(system, model)
    if provider in ENDPOINTS:
        return OpenAIChat(system, model, provider)
    if provider == "fake":
        return FakeChat(system, model)
    raise ValueError(f"unknown provider {provider!r}; use one of: {', '.join(PROVIDERS)}")

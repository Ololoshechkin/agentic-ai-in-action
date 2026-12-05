# Project 1 — your own ACP agent in Python

Reference solution for **live coding 01** of the workshop *Open Agents, Real ROI*.
A small but real coding agent that speaks the [Agent Client Protocol](https://agentclientprotocol.com):
it runs in IntelliJ IDEA (and in Zed, Neovim, Emacs, Obsidian, OpenClaw… — any ACP client) with
zero IDE plugin code.

```
IDE / ACP client ◄── JSON-RPC over stdio ──► myagent ──► LLM (Anthropic · OpenAI-compatible · scripted fake)
                                                 │
                                                 └── tools: read_file · write_file · list_files · search · run_command
```

What it demonstrates:

- **The ACP handshake and session model** — `initialize`, `session/new` with session modes, `session/prompt`, `session/cancel`.
- **Streaming** — answers arrive as `agent_message_chunk` updates while the model is still typing.
- **Tool calls as first-class UI** — every tool runs as a `tool_call` / `tool_call_update` pair with a kind
  (read, edit, search, execute), a status, locations the IDE can jump to, and a real **diff** for edits.
- **Permissions** — edits and commands go through `session/request_permission`; the IDE shows its own dialog,
  "always allow" is remembered per session, a rejected action is reported to the model, not retried.
- **Guardrail levels** — session modes *Ask* (read-only), *Build* (ask before acting), *Brave* (full autonomy),
  switchable from the IDE.
- **No model lock-in** — the agent loop talks to a tiny `Chat` interface; providers are a deployment detail.

## Layout

| File | Role |
|---|---|
| `myagent/agent.py` | The ACP side: handshake, sessions, the prompt turn, tool-call updates, permissions, cancellation |
| `myagent/llm.py` | The model side: `Chat` interface with `AnthropicChat`, `OpenAIChat` (OpenAI, Gemini, Ollama, gateways) and `FakeChat` (scripted, for tests) |
| `myagent/tools.py` | The hands: five workspace tools, confined to the session's working directory |
| `myagent/prompts.py` | The system prompt |
| `myagent/settings.py` | Reads `.myagent/settings` — the per-workspace provider / model choice |
| `tests/test_protocol.py` | Drives the agent like an IDE would, with a scripted model — no API key needed |
| `run.sh` | What the IDE launches |

## Prerequisites

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- A model: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for a gateway), `GEMINI_API_KEY`, or a local Ollama
- IntelliJ IDEA 2026.3 (or any JetBrains IDE) with [Air](https://www.jetbrains.com/air/ides/) — or any other ACP client

## Set up and test

```bash
cd projects/project-1
uv sync                 # creates .venv with the ACP SDK, anthropic, openai and pytest
uv run pytest -q        # protocol tests with the scripted model (no API key)
```

Talk to the agent by hand — an ACP agent is just a process reading JSON-RPC from stdin:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1}}' \
  '{"jsonrpc":"2.0","id":2,"method":"session/new","params":{"cwd":"'"$PWD"'","mcpServers":[]}}' \
  | MYAGENT_PROVIDER=fake ./run.sh
```

## Register it in IntelliJ IDEA

Add the agent to `~/.jetbrains/acp.json` (or use **Add Custom Agent** in the AI chat tool window), see
`acp.json.example`:

```json
{
  "agent_servers": {
    "My Agent (Python)": {
      "command": "/absolute/path/to/projects/project-1/run.sh",
      "args": [],
      "env": { "ANTHROPIC_API_KEY": "sk-ant-..." }
    }
  }
}
```

Pick *My Agent (Python)* in the agent selector of the AI chat and give it a task, for example
*"Add a `--version` flag to the CLI and a test for it"*. Watch the tool-call cards, approve the first
edit, open the diff, switch the session mode to *Brave* and ask again.

Zed uses the same shape under `agent_servers` in its `settings.json`.

## Configuration

| Variable | Meaning | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | use Claude through the Anthropic SDK | — |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | use OpenAI, or any OpenAI-compatible gateway via the base URL | api.openai.com |
| `GEMINI_API_KEY`, `GEMINI_BASE_URL` | use Gemini through its OpenAI-compatible endpoint | generativelanguage.googleapis.com |
| `OLLAMA_BASE_URL` | local Ollama server (no key) | `http://localhost:11434/v1` |
| `MYAGENT_PROVIDER` | force a provider: `anthropic`, `openai`, `gemini`, `ollama`, `fake` | auto-detected from the keys |
| `MYAGENT_MODEL` | model id for the env-selected provider | `claude-opus-5-5` / `gpt-5` / `gemini-2.5-pro` / `llama3.1` |
| `MYAGENT_EFFORT` | Claude effort: `low` … `max` | `medium` |
| `MYAGENT_FAKE_SCRIPT` | JSON script for the fake provider (see `llm.py`) | echo |
| `MYAGENT_LOG` | log level on stderr | `INFO` |

### Switching the model from the chat

The workspace file `.myagent/settings` overrides the environment and is re-read before every message:

```
# Which model answers
provider = openai
model = gpt-5
```

Just ask the agent — *"switch to OpenAI"*, *"use gemini-2.5-flash"* — and it edits this file with `write_file`
(you get the usual diff and permission prompt). The switch applies from your next message; the conversation
so far is handed to the new model as a transcript. API keys stay in the environment, never in this file:
put every key you want to switch between into the `env` block of `acp.json`.

## Live-coding script (what to ask the vibe-coding agent, in order)

1. *"Create a Python project `myagent` with the `agent-client-protocol` SDK: an `Agent` that implements
   `initialize`, `new_session`, `prompt` and `cancel`, run over stdio with `run_agent`. The prompt should stream
   'Hello, IDE!' as an `agent_message_chunk`. Log to stderr only."*
   → register `run.sh` in `~/.jetbrains/acp.json`, say hello from the IDE.
2. *"Add an LLM loop (Anthropic SDK, streamed) with five tools: read_file, write_file, list_files, search,
   run_command, confined to the session's cwd. Report every tool as a `tool_call` + `tool_call_update` with a kind,
   locations and a diff for writes."*
   → ask the agent in the IDE to create a file; show the tool-call card and the diff.
3. *"Before writes and commands call `session/request_permission` with allow-once / always / reject options;
   add session modes ask / build / brave. Make `session/cancel` stop the running turn."*
   → approve one edit, reject one command, cancel a long command.
4. *"Add a scripted fake provider and a pytest that drives the agent over ACP without an API key."*
   → `uv run pytest -q`.

Checkpoints are in this repository; if model access misbehaves during the demo, run with
`MYAGENT_PROVIDER=fake` and a script.

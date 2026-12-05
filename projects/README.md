# Workshop projects — reference solutions

Three Python projects, one per live-coding block of *Open Agents, Real ROI: Building a Multi-Agent
Development Ecosystem with ACP*. Each project is a complete, tested agent and the starting point of the
next one, so you can join at any step.

| Step | Project | What you get | Tests |
|---|---|---|---|
| Live 01 | [project-1](project-1) | A real ACP coding agent in Python: handshake, sessions and modes, LLM loop with five tools, streamed tool calls with diffs, permission requests, cancellation. Runs in IntelliJ IDEA, Zed, … | `uv run pytest -q` — 6 protocol tests with a scripted model |
| Live 02 | [project-2](project-2) | + the IDE's MCP tools (code intelligence, run configurations, debugger), Claude-format skills discovered from user / project / IDE directories and offered as slash commands, a Java demo project with a planted bug for `ij-debugger` | 13 tests incl. a toy MCP server |
| Live 03 | [project-3](project-3) | + orchestration: `/delegate`, `/workflow` (implement → verify → repair), a `delegate` tool, children as ACP subagent sessions, brokered permissions, scripted workers for rehearsal | 33 tests incl. real ACP worker subprocesses |

## Prerequisites

- Python 3.11+ and [uv](https://docs.astral.sh/uv/) (`uv sync` in a project creates `.venv` and installs it)
- A model for live use: `ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for Gemini, Ollama, gateways).
  Tests need no key: `MYAGENT_PROVIDER=fake` plays scripts.
- An ACP client: IntelliJ IDEA 2026.3 with Air (or any JetBrains IDE), Zed, Neovim, …
- For project-3 with real delegates: `npx` plus authenticated Claude Code and Codex.

## Register an agent in IntelliJ IDEA

Each project has a `run.sh` and an `acp.json.example`. Add the entry to `~/.jetbrains/acp.json`
(or use *Add Custom Agent* in the AI chat), pick the agent in the chat's agent selector, done.
Keep `"default_mcp_settings": {"use_idea_mcp": true}` so the IDE passes its own MCP server to the agent
(project-2 and project-3 use it).

## Repository map

```
projects/
├── project-1/   myagent/{agent,llm,tools,prompts}.py · tests/test_protocol.py
├── project-2/   + myagent/{mcp_tools,skills}.py · tests/{test_mcp,test_skills}.py · demo/{BUG.md,fix.patch,pricing/ (Java)}
└── project-3/   + myagent/{orchestra,workflow}.py · tests/{scripted_worker,test_workflow}.py
```

The agent package is called `myagent` in all three; the IDE shows it as *My Agent (Python)*.

## Vibe-coding the projects live

Each README ends with the prompts to give the IDE's coding agent, in order, with the checkpoint to show after
each one. The projects here are the targets those prompts converge to — use them as the fallback when a
step misbehaves on stage.

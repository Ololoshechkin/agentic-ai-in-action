# Open Agents, Real ROI — building a multi-agent development ecosystem with ACP

Workshop (60 min) for *Agentic AI in Action: From UAE Vision to Production Reality*, the pre-GITEX event at
the DMCC AI Centre with JetBrains and Google for Developers — Dubai, 6 December 2026.

> Avoid vendor lock-in across agents and models, and boost agent efficiency with IDE code intelligence.

| Folder | Contents |
|---|---|
| [`slides/`](slides) | The deck: `slides/index.html` (reveal.js, no build step), speaker notes inside (press `N`), running order in `slides/README.md` |
| [`projects/`](projects) | Reference solutions for the three live-coding blocks, each a tested Python ACP agent: [project-1](projects/project-1) your own agent · [project-2](projects/project-2) IDE tools and skills, a Java bug hunted with `ij-debugger` · [project-3](projects/project-3) the multi-agent workflow |

## The hour in one picture

```
01 The problem      several agents, several APIs: N × M integrations, lock-in, blind agents, no composition
02 ACP              one protocol in the middle (Zed + JetBrains, Apache 2.0); who uses it; OpenClaw; ACP vs MCP vs A2A
03 Protocol basics  JSON-RPC over stdio · initialize → session/new → session/prompt · session/update events · tool calls · permissions · schema & SDKs
   LIVE 01          build your own agent in Python (agent-client-protocol SDK) and plug it into IntelliJ IDEA
04 Intelligence     IDE MCP tools + skills served to any agent · ij-debugger
   LIVE 02          mount IDE tools, load Claude-format skills, debug the agent with the agent
05 Multi-agent      agent as ACP client · implement → verify → repair · subagent sessions
   LIVE 03          orchestrate Codex, Claude Code and your agent in one workflow
```

## Quick start

```bash
open slides/index.html                       # the deck
cd projects/project-1 && uv sync && uv run pytest -q   # the first agent, tested without an API key
```

Register `projects/project-N/run.sh` in `~/.jetbrains/acp.json` (see each project's `acp.json.example`) to run
the agents inside IntelliJ IDEA.

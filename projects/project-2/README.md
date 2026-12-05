# Project 2 — IDE code intelligence and skills

Reference solution for **live coding 02** of the workshop *Open Agents, Real ROI*.
Starts from [project-1](../project-1) and adds the two things that make an agent efficient
inside an IDE: the **IDE's own tools** and **skills** that explain how to use them.
Then it uses both to hunt a planted bug in a small Java project with the `ij-debugger` skill.

```
IDE ──ACP──► myagent ──► LLM
 │              │
 │  session/new │ mcpServers: [{type: stdio, command: idea, args: [stdioMcpServer], env: [IJ_MCP_*]}]
 │              ▼
 └──MCP (stdio)─ IDE tools: execute_tool → xdebug_*, get_run_configurations, execute_run_configuration, …
                │
                └── skills: ~/.claude/skills · <project>/.claude/skills · IDE skill roots (_meta.additionalRoots)
```

## What is new compared with project-1

| File | What it does |
|---|---|
| `myagent/mcp_tools.py` | Connects to every MCP server the client passes with `session/new` (stdio, HTTP, SSE), lists their tools and exposes them to the model as `<server>__<tool>`. IntelliJ IDEA passes its own server — that is where run configurations and the debugger come from. IntelliJ IDEA 2026.3 exposes a single router tool, `execute_tool`, whose `command` string names the IDE tool and its arguments (`xdebug_get_debugger_status --projectPath …`). |
| `myagent/skills.py` | Discovers Claude-format skills (`SKILL.md` with `name`/`description` frontmatter) from user, project and IDE directories; project overrides user overrides extra roots. Loads a skill's body on demand. |
| `myagent/agent.py` | Mounts MCP servers and discovers skills per session; advertises skills as slash commands (`available_commands_update`); handles `/skills`, `/reload`, `/<skill> …`; offers the model a `load_skill` tool; IDE tool calls show up in the chat as tool-call cards and ask for permission when they execute something. |
| `myagent/prompts.py` | The system prompt now lists the IDE tools and the skill catalog. |
| `tests/test_mcp.py`, `tests/toy_mcp_server.py` | A two-tool MCP server stands in for the IDE; the tests check mounting, naming, kinds, permissions and failure handling. |
| `tests/test_skills.py` | Discovery precedence, frontmatter parsing, slash-command advertising and invocation over ACP. |
| `demo/` | `pricing/`, a small Java 17 / Maven project with a deliberately planted bug; `BUG.md` with the script for the live debugging session; `fix.patch`; `rehearse.py`, which plays the IDE for the agent so the demo can be rehearsed headlessly. |

### How the IDE hands over its tools

When the AI chat starts a session it sends, among others:

```json
{"type": "stdio", "name": "jetbrains_air_ide",
 "command": "/Applications/IntelliJ IDEA Ultimate.app/Contents/MacOS/idea", "args": ["stdioMcpServer"],
 "env": [{"name": "IJ_MCP_SERVER_PROJECT_PATH", "value": "…"}, {"name": "IJ_MCP_SERVER_PORT", "value": "…"}, {"name": "IJ_MCP_AUTH_TOKEN", "value": "…"}]}
```

plus `_meta.additionalRoots` pointing at the directories where it serves its skills to agents.
`mount_all()` starts that command, speaks MCP to it and registers its tools; `discover()` scans the roots.
The IDE's server only serves projects that are open in the IDE, and it offers one router tool, `execute_tool`;
the `ij-debugger` skill knows this and calls every debugger tool through it.
Enable *use IDE MCP server* in the IDE's ACP settings (it is the default in `~/.jetbrains/acp.json`:
`"default_mcp_settings": {"use_idea_mcp": true}`).

### Skills

- Format: a directory with `SKILL.md`; YAML frontmatter with `name` and `description`; the body is the procedure.
  Supporting files sit next to it (the real `ij-debugger` has `reference/tools.md` and one page per debugger tool).
- Discovery order (low → high precedence): `MYAGENT_SKILL_DIRS`, the session's additional directories and
  `_meta.additionalRoots` → `~/.claude/skills`, `~/.agents/skills` → `<cwd>/.claude/skills`, `<cwd>/.agents/skills`.
- Activation: the IDE shows every skill as `/name`; the model can also call `load_skill` when a description matches.
  Loading injects the body into the conversation; reference files are read with `read_file`, which may read inside
  skill directories even though they sit outside the workspace (writes stay inside the workspace).

To point the agent at the IDE's bundled skills explicitly (if the client does not pass roots), set
`MYAGENT_SKILL_DIRS` to the IDE's skill view, e.g.
`~/Library/Caches/JetBrains/IntelliJIdea2026.3/air/skill-views/claude` (macOS).

## Set up and test

```bash
cd projects/project-2
uv sync
uv run pytest -q
(cd demo/pricing && mvn -q test)   # 2 of 4 fail: that is the planted bug for the demo
```

Register `run.sh` in `~/.jetbrains/acp.json` as in project-1 (see `acp.json.example`), then in the IDE chat:

```
/skills                      → lists the IDE tools and the skills found
/ij-debugger <question>      → runs the debugger skill
```

## Live-coding script

1. *"Connect to the MCP servers passed in `session/new` (stdio and HTTP) with the `mcp` SDK, list their tools and
   expose them to the model as `<server>__<tool>`; report calls as tool_call cards; execute-like tools need permission."*
   → `/skills` in the IDE shows the IDE's tools. Ask: *"Which run configurations does this project have?"*
2. *"Discover Claude-format skills (SKILL.md frontmatter) from `~/.claude/skills`, `<cwd>/.claude/skills` and the
   roots the client passes; project beats user beats extra. Advertise them as slash commands; add a `load_skill` tool."*
   → `/ij-debugger` appears in the command popup.
3. Switch to the Java demo project: `cp -R demo/pricing ~/tmp/pricing-demo`, open it in IntelliJ IDEA (trust it, let
   Maven import), run `PricingEngineTest` once → **2 of 4 tests fail**: the totals of orders with a coupon are wrong.
4. In the IDE chat, with *My Agent* selected: *"/ij-debugger Two tests in PricingEngineTest fail: … Find the root
   cause with the debugger, fix it, and re-run the tests."* The agent loads the skill, puts a logpoint on the rule loop
   in `PricingEngine.price`, debugs the failing test, drains the logpoint events and sees the rules run as
   `vat → welcome-coupon → gold-tier` instead of in registration order, fixes `RuleRegistry` (`HashMap` →
   `LinkedHashMap`), re-runs → green. See `demo/BUG.md` for the exact flow, the rehearsal log and the fallbacks.

## Caveats worth saying out loud

- The debugger tools come from the IDE's MCP server and `ij-debugger` is logpoint-first: logpoint event tails are
  populated by JVM debuggers only, which is why the demo target is a Java project (`demo/pricing`) and not the
  Python agent itself. The project must be open in the IDE: the MCP server only serves open projects.
- IDE tools of kind `execute` (debugger sessions, run configurations) ask for permission in *Build* mode and run
  without questions in *Brave* mode.

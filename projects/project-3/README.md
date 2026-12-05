# Project 3 — a multi-agent workflow over ACP

Reference solution for **live coding 03** of the workshop *Open Agents, Real ROI*.
Starts from [project-2](../project-2) and turns the agent into an **orchestrator**: it still serves ACP
upwards to the IDE, and now also consumes ACP downwards — spawning Claude Code, Codex, Gemini CLI or a
second copy of itself as subprocesses, exactly the way the IDE spawns it.

```
IDE ──ACP──► myagent (orchestrator)
                │  /delegate · /workflow · the `delegate` tool
                ├──ACP──► Codex            (implement)
                ├──ACP──► My Agent #2      (review, with IDE tools)
                └──ACP──► Claude Code      (repair)
             children shown as subagent sessions · their permission requests land in the IDE's dialog
```

## What is new compared with project-2

| File | What it does |
|---|---|
| `myagent/orchestra.py` | `run_delegate()`: spawn an agent over stdio with the SDK's `spawn_agent_process`, `initialize` → `session/new` (same cwd, the IDE's MCP servers forwarded) → `prompt`, stream its updates through a `Bridge`, forward cancellation and timeouts, terminate the process. Built-in specs for `claude`, `codex`, `gemini`, `self`; override any command with `MYAGENT_AGENT_<ID>`. The Claude Code and Codex adapters are started from a binary already on the machine (on `PATH`, else the newest copy in IntelliJ IDEA's `acp-agents` cache) and only fall back to `npx -y`, which re-resolves the package online first. |
| `myagent/workflow.py` | Implement → verify → repair. Runs the configured checks itself; routes failures to the repairer; optional review stage; bounded repairs; a Markdown report where exit codes are the evidence. Config in `.myagent/workflow.json`, defaults detected (pytest, npm, go, gradle). Reports each stage's start and end to an `Observer`. |
| `myagent/agent.py` | `/agents`, `/delegate <agent> <task>`, `/workflow <task>`; a `delegate` tool for the model; `IdeBridge` announces children with `subagent_update` when the client supports subagents (events then flow under the child's session id) and flattens them into the chat otherwise; child permission requests are brokered by session mode (Build → ask the user, Brave → allow, Ask → reject). `WorkflowObserver` reports every stage - chat line, tool-call card, plan, journal, log - so the IDE always says which stage runs on which agent. |
| `myagent/settings.py` | Switch models mid-chat. `.myagent/model.json` (`provider`, `model`, `effort`) is re-read at the start of every turn and wins over the environment; `/model` writes it. Every session keeps a JSON-lines log in `.myagent/sessions/<id>.log`; after a switch the new model gets that transcript with the next message, so the conversation carries over across providers. Effort reaches Claude as `output_config.effort` and OpenAI-compatible endpoints as `reasoning_effort` (only when set). |
| `tests/scripted_worker.py` | A real ACP agent with scripted behaviour standing in for Claude Code / Codex: writes a file, asks for permission, answers reviews, waits for cancellation. |
| `tests/test_workflow.py` | Delegation in both client modes, brokered permissions, cancellation reaching the child, the `delegate` tool, and the workflow's success / repair / limit / blocked / unconfigured paths. |

## Set up and test

```bash
cd projects/project-3
uv sync
uv run pytest -q
```

For real delegates, install and authenticate the adapters once:

```bash
npx -y @agentclientprotocol/claude-agent-acp --help   # Claude Code (needs `claude` login)
npx -y @agentclientprotocol/codex-acp --help          # Codex (needs Codex login)
```

Register `run.sh` in `~/.jetbrains/acp.json` (see `acp.json.example`). Setting `MYAGENT_AGENT_SELF` to
project-2's `run.sh` makes the reviewer the step-2 agent with IDE tools and skills. In the IDE chat:

```
/agents
/delegate codex Add a --dry-run flag to deploy.sh
/workflow Fix the failing test in tests/test_parser.py and keep the public API unchanged
```

Switch the model without restarting; the conversation comes along:

```
/model                          # show the current model
/model openai gpt-5 medium      # provider, model, effort
/model effort high              # only the effort
```

Example `.myagent/workflow.json` in the workspace being changed:

```json
{
  "implementer": "codex",
  "repairer": "claude",
  "reviewer": "self",
  "checks": [{"name": "tests", "command": "pytest -q", "timeout": 300}],
  "maxRepairs": 2
}
```

## Watching a workflow: which stage runs on which agent

Every stage of `/workflow` (and every `/delegate`) is reported wherever the IDE can show it:

- **Chat** - `▶ **Stage 1 · implement → Codex** · npx -y @agentclientprotocol/codex-acp` when a stage starts,
  `✔ **Stage 1 · implement → Codex**: end_turn in 2m 05s` (or `✘ … fail in 31.0s`) when it ends, then the report
  table with a time column.
- **Tool-call cards** - `Stage 1: implement → Codex` stays *in progress* while the stage runs and holds the child's
  summary afterwards; the checks are `run_command` cards with the real test output.
- **Plan** (`session/update` → `plan`) - the stages done, running and ahead, re-sent at every transition.
- **Child sessions** - with a client that supports subagents (IntelliJ IDEA does) each child is its own session,
  titled `Codex: implement (stage 1)`, `Claude Code: repair (stage 3)`, `My Agent: review (stage 5)`; its permission
  requests reach the IDE's dialog with the same prefix. Clients without subagents get the same title inline.
- **Journal** - `.myagent/sessions/<session id>.log` gets the command, one `stage` entry per start and end, and the
  report, so a model switched in later knows what happened.
- **Log** (stderr, INFO) - `workflow 1a2b3c4d: stage 1 implement -> codex (npx -y …)`, the child's handshake
  (`codex: connected to codex-acp 2.13.0 (pid 4242, protocol 1)`), its own stderr relayed line by line as `[codex] …`,
  and `codex: finished with end_turn after 125.3s`. IntelliJ IDEA copies the agent's stderr into `idea.log` (lines
  tagged `[acp.gitex-multiagent] stderr:`); set `MYAGENT_LOG_FILE=/path/to/file` in the acp.json `env` to also get
  it in a file of your own.

`demo/` is a ready-made rehearsal: a task, a script that prepares a throw-away copy of this project, and `drive.py`,
which launches the agent from its `~/.jetbrains/acp.json` entry exactly like the IDE does and prints all of the
above in a terminal. See [`demo/README.md`](demo/README.md).

## Live-coding script

1. *"Add `orchestra.py`: spawn another ACP agent as a subprocess with the SDK, do the handshake, send one prompt,
   collect its text. Built-in commands for claude (`npx -y @agentclientprotocol/claude-agent-acp`), codex, gemini
   and self, overridable by env. Add `/agents` and `/delegate <agent> <task>`."*
   → `/delegate codex …` in the IDE; the child's text appears in the chat.
2. *"Forward the child's permission requests to the IDE through `session/request_permission` with the child's name
   in the title; in Brave mode allow, in Ask mode reject. If the client advertised `subagents`, announce the child
   with `subagent_update` and send its updates under the child's session id."*
   → the IDE shows the child as its own session; approve one of its edits from the parent chat.
3. *"Add `/workflow <task>`: implementer → configured checks (run as tool calls, permission in Build mode) →
   repairer with the failing output, at most N times → optional reviewer → Markdown report."*
   → run it on a workspace with one deliberately failing test; watch three agents, one chat.
4. Rehearsal without real agents: `MYAGENT_AGENT_CODEX="python tests/scripted_worker.py codex"` (same for claude
   and self) plus `WORKER_SCENARIO=repair` reproduces the implement → fail → repair → pass path offline.

## Design notes

- The orchestrator owns routing, permissions, cancellation and limits; a transport-success response from a child
  is not an engineering success — the checks decide.
- Children receive the IDE's MCP servers with their session, so Codex and Claude get IDE tools too.
- A child's stderr is read continuously and relayed into the orchestrator's log tagged with the agent id: one log
  tells the whole story, and a talkative child can never fill its pipe and stall.
- Stage timeout: `MYAGENT_DELEGATE_TIMEOUT` seconds (default 20 minutes). Cancelling the parent turn sends
  `session/cancel` to the running child and terminates its process.

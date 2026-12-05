# Demo: one `/workflow`, three agents, every stage visible

A rehearsal of live coding 03 on a throw-away copy of this project. The orchestrator - this project's
`run.sh`, registered in the IDE as **Gitex MultiAgent** - hands the task to **Codex** (implementer), runs the
test suite itself, routes failures to **Claude Code** (repairer) and asks **My Agent** from project-2
(reviewer) for a verdict. Each stage is announced in the chat, kept as a tool-call card while it runs, listed in
an ACP plan, shown as its own child session, written to the session journal and logged.

```
you ──/workflow──► Gitex MultiAgent (project-3)
                     ├─ stage 1  implement → Codex            child session "Codex: implement (stage 1)"
                     ├─ stage 2  check     → orchestrator     run_command card: uv run pytest -q
                     ├─ stage 3  repair    → Claude Code      only if a check failed (max 2 times)
                     └─ stage n  review    → My Agent         project-2's agent: VERDICT: PASS / FAIL
```

## 1. Prepare the workspace

```bash
demo/setup-workspace.sh                 # → ~/tmp/acp-gitex-project-3 (pass another path as $1)
```

Copies project-3 without `.venv` and `demo/`, runs `uv sync` (a copied `.venv` would still import the original
package), commits a git baseline (the reviewer runs `git diff`; `git diff` also shows you what the agents did),
and writes `.myagent/workflow.json`:

```json
{"implementer": "codex", "repairer": "claude", "reviewer": "self",
 "checks": [{"name": "pytest", "command": "uv run pytest -q", "timeout": 600}], "maxRepairs": 2}
```

Prerequisites: the **Gitex MultiAgent** entry in `~/.jetbrains/acp.json` (`ANTHROPIC_API_KEY`,
`MYAGENT_MODEL`, `MYAGENT_AGENT_SELF` → project-2's `run.sh`, `MYAGENT_LOG=INFO`); the Claude Code and Codex
adapters - the orchestrator starts the copies IntelliJ IDEA has already downloaded (`~/Library/Caches/JetBrains/
<IDE>/acp-agents/{claude-acp,codex-acp}/<version>/node_modules/.bin/`) and falls back to `npx -y` only when none
is installed; Claude Code authenticates with the entry's `ANTHROPIC_API_KEY`, Codex with whatever `~/.codex` is
configured for (a login, or on a JetBrains machine the Central proxy; the entry's `OPENAI_API_KEY` is not used).

## 2. The task

[`task.txt`](task.txt) - paste it as one message:

> /workflow Add a `/history` slash command to myagent: it replies with the last 10 entries of this session's
> journal … add a test to `tests/test_model_switch.py` … Keep all existing tests passing.

Why this one: the implementer must read two files first (`agent.py`, `settings.py`), the definition of done
is crisp (a new test plus the existing suite, run by the orchestrator, not trusted from a summary), the
reviewer has a real diff to judge, and afterwards you can type `/history` in the agent's chat and see the
result of the workflow in the workflow's own journal.

## 3. Run it

**In the IDE:** open the copy, pick *Gitex MultiAgent* in the chat, keep **Build** mode (every child
permission request lands in the IDE's dialog, titled `[Codex: implement (stage 1)] …`) or switch to **Brave**
(no questions), paste the task.

**From a terminal** - `drive.py` is an IDE stand-in: it reads the agent's command and `env` from the
`acp.json` entry, launches it with a clean environment (only `PATH`, `HOME`, locale and that `env`), advertises
subagent support like IntelliJ IDEA, prints every `session/update`, answers permission requests, and tees the
agent's log into `<workspace>/.myagent/drive.log`:

```bash
.venv/bin/python demo/drive.py --cwd ~/tmp/acp-gitex-project-3 "@demo/task.txt"
.venv/bin/python demo/drive.py --cwd ~/tmp/acp-gitex-project-3 --mode brave "/agents" "/delegate codex Reply with the word pong"
.venv/bin/python demo/drive.py --help      # --mode, --decision reject_once, --no-subagents, --env KEY=VALUE, --agent, --log
```

## 4. What you see, and where

| Channel | What | Where |
|---|---|---|
| Chat | `▶ **Stage 1 · implement → Codex** · <command>` when a stage starts, `✔ **Stage 1 · implement → Codex**: end_turn in 2m 05s` (`✘ … fail in 31.0s`) when it ends, then the report table with a time column | the orchestrator's chat |
| Tool-call cards | `Stage 1: implement → Codex` stays *in progress* while the stage runs and holds the child's summary afterwards; checks are `run_command` cards with the real test output | the orchestrator's chat |
| Plan | `[x] implement → Codex · end_turn · 2m 05s` · `[>] check → orchestrator: uv run pytest -q` · `[ ] review → My Agent` - re-sent at every transition (`session/update` → `plan`) | the IDE's plan view |
| Child sessions | `Codex: implement (stage 1)`, `Claude Code: repair (stage 3)`, `My Agent: review (stage 5)` with the child's own messages, tool calls and permission requests | subagent sessions (`subagent_update`); flattened into the chat for clients without subagent support |
| Journal | `{"role": "stage", "text": "1 implement -> codex: started"}` … `"1 implement -> codex: end_turn in 2m 05s"`, then the report | `<workspace>/.myagent/sessions/<session id>.log` |
| Log | `workflow 53fa6ec8: stage 1 implement -> codex (…/codex-acp)` · `codex: connected to @agentclientprotocol/codex-acp 2.13.0 (pid 53476, protocol 1)` · `[codex] …` (the child's own stderr, relayed) · `codex: finished with end_turn after 125.3s (…)` | stderr → IntelliJ's `idea.log` (lines tagged `[acp.gitex-multiagent] stderr:`), `MYAGENT_LOG_FILE=/path` in the entry's `env`, or `drive.log` |

## 5. Offline rehearsal

No network, no logins: the scripted workers from the tests play the three agents, and `WORKER_SCENARIO=repair`
makes the implementer break the check so the repair path runs.

```bash
W="$PWD/tests/scripted_worker.py"
.venv/bin/python demo/drive.py --cwd ~/tmp/acp-gitex-project-3 --mode brave \
  --env MYAGENT_AGENT_CODEX="$PWD/.venv/bin/python $W codex" --env MYAGENT_AGENT_CLAUDE="$PWD/.venv/bin/python $W claude" \
  --env MYAGENT_AGENT_SELF="$PWD/.venv/bin/python $W self" --env WORKER_SCENARIO=repair "/workflow make result.txt say fixed"
```

(`tests/test_workflow.py::test_workflow_reports_every_stage_to_the_ide` is this path, with every channel asserted.)

## Troubleshooting

- **The wrong model answers / an OpenAI 401 from a Claude-configured entry** - `.myagent/model.json` in the
  *workspace* (written by `/model`) wins over the entry's env; delete it or `/model anthropic`.
- **A delegate hangs for minutes before doing anything** - that is `npx -y` resolving the adapter against the
  registry on a slow network. `/agents` shows which command each delegate uses; pin one with
  `MYAGENT_AGENT_CLAUDE` / `MYAGENT_AGENT_CODEX` (IDE cache paths above) if nothing was discovered.
- **Codex: `Missing optional dependency @openai/codex-darwin-arm64`** - a broken npx cache entry
  (`~/.npm/_npx/<hash>`); remove it, or use the IDE-cached binary.
- **Nothing in the IDE's child sessions** - the client did not advertise `subagents`; the same titles then appear
  inline in the chat (`**→ Codex: implement (stage 1)**`).

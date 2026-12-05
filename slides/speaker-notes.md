# Open Agents, Real ROI — speaker notes

Pre-GITEX · DMCC AI Centre · 6 December 2026 · 60 minutes. Press N in the deck for the same notes on screen.

## 1. Open Agents, Real ROI.

`#/title` · Agentic AI in Action · Pre-GITEX · DMCC AI Centre · Dubai · 6 December 2026

30 seconds. Promise of the hour: no vendor lock-in across agents and models, agents that are measurably more efficient thanks to IDE intelligence, and agents that orchestrate agents — all through one open protocol. Three live-coding blocks; protect their time.

## 2. Vadim Briliantov

`#/about` · Hello, Dubai

30 seconds. Then straight to the problem.

## 3. Three short lessons, three live builds

`#/plan` · Plan for the next 60 minutes

Plan. Three builds, each starting from the previous project; attendees can jump in at any step (project-1, project-2, project-3).

## 4. Every team now runs several coding agents

`#/problem` · 01 · The problem

Ask the room: who uses more than one coding agent? Who has switched agents in the last six months?

## 5. What “several agents, several APIs” costs you

`#/costs` · 01 · The problem

One click per card. The last two are the ROI part of the title: efficiency and composition. Integration and lock-in are the “open” part.

## 6. Every client × every agent

`#/nxm` · 01 · The problem

Thought experiment without a protocol. Click: one client integrates its agents by hand. Click, click, click: every new client repeats the work; every new agent repeats it on the other side.

## 7. One protocol in the middle

`#/nplusm` · 02 · The solution

Each side implements the protocol once. N × M becomes N + M. This is what ends lock-in: the IDE, your skills and your workflows stay when you swap the agent or the model behind it.

## 8. Why not just use the agent’s SDK?

`#/why-not-sdk` · 02 · The solution

Be fair: for a single agent in a single product, the SDK is the right tool. The protocol is for the ecosystem case, which is where every engineering org is heading.

## 9. ACP

`#/acp` · 02 · The solution

Say the full name once. Pronounce the thesis: the protocol decouples where you work from who does the work.

## 10. Agent, client, protocol

`#/acp-what` · 02 · Agent Client Protocol

Three clicks. Zed created it in August 2025 with Gemini CLI as the first agent; JetBrains became co-maintainer in October 2025. Both companies ship on it, so it is not going anywhere.

## 11. Who speaks ACP today

`#/ecosystem` · 02 · Where ACP is used

Clients on the left: editors, terminals, notebooks, desktop apps, a note-taking app and a chat assistant. Agents on the right: the big vendors and open source. New entries every week; the registry lets a client install an agent from a catalog.

## 12. OpenClaw

`#/openclaw` · 02 · Where ACP is used · beyond editors

Why they chose ACP (from their docs and the acpx author): users wanted the real Claude Code and Codex in Telegram and Discord instead of OpenClaw’s own wrapped harness; going through the official CLIs keeps them within each vendor’s terms; ACP gives steer/cancel/status so long-running work does not hang the assistant; and one protocol covers every harness. How: the acpx backend spawns adapters via npx, thread bindings make a Discord thread or Telegram topic a persistent session, resume needs session/load. The reverse direction, openclaw acp, turns the assistant itself into an ACP agent for IDEs.

## 13. Different jobs — they stack

`#/jobs` · 02 · ACP vs MCP vs A2A

Three clicks. Not competitors: MCP is agent-to-tool, A2A is agent-to-agent at a distance, ACP is human-plus-agent in the place where the human works.

## 14. How ACP works

`#/basics` · 03 · Protocol basics

Transition: enough motivation, now the mechanics. Everything here is v1, the version shipping today.

## 15. Transport

`#/transport` · 03 · Protocol basics

Click: the client launches the agent as a subprocess. Click: one JSON-RPC message per line over stdin and stdout; stderr is yours for logs — never print to stdout. Then the three message kinds. Same idea as LSP and MCP, so every language already has the plumbing.

## 16. Roles

`#/roles` · 03 · Protocol basics

Two clicks. Remember the optional client-side file system and terminal capabilities: our Python agent will use its own tools, which is what most agents do.

## 17. Building blocks

`#/blocks` · 03 · Protocol basics

Click: a connection is one agent process. Click: sessions are independent conversations, each with a working directory and the MCP servers the client wants the agent to use. Click: a prompt turn is one user message until the agent is done. Click: inside a turn the agent streams updates and may ask the client for things.

## 18. Setup: from launch to first prompt

`#/setup` · 03 · Protocol basics · flow

Click: initialize agrees on the protocol version and exchanges capabilities. Click: authenticate only if the agent advertises auth methods. Click: session/new with cwd and MCP servers, or load/resume an earlier session. Click: prompts, repeated.

## 19. One prompt turn on the wire

`#/wire` · 03 · Protocol basics · one prompt turn

One click per message. Point out: requests and results are separate messages; session/update is a notification; the permission request comes from the agent while session/prompt is still open; the turn ends with a stopReason. session/cancel is a notification from the client; the agent then answers the prompt with stopReason cancelled.

## 20. Events: session/update variants

`#/events` · 03 · Protocol basics · events

No clicks. The two rows we will use most today are message chunks and tool calls. available_commands_update is how our skills will show up in the IDE. The last row is what makes live 03 visible in the UI.

## 21. Tool calls are structured, not text

`#/toolcalls` · 03 · Protocol basics · schema

Click: the fields. Click: what the IDE makes of them: a real diff view, live status, icons by kind. This is where ACP earns its keep compared with piping a CLI into a panel.

## 22. Permissions: the user decides

`#/permissions` · 03 · Protocol basics · schema

Click: the request. Click: how the IDE shows it. The agent offers the options and owns what always means; the client asks the user or answers from saved settings; an unknown outcome is never allow. Our agent will ask before every write and every command.

## 23. Capabilities, extensibility, versions

`#/capabilities` · 03 · Protocol basics

Three clicks. Not advertised means not used. v2 is in Preview: same ideas, fewer assumptions; v1 and v2 will live side by side for a while. Today we build on v1.

## 24. The schema is the contract

`#/schema` · 03 · Protocol basics · schema & SDKs

Three clicks. The schema is why a Python agent written this afternoon works in an IDE written in Kotlin and an editor written in Rust.

## 25. A complete ACP agent in 20 lines

`#/minimal` · 03 · Protocol basics · in code

This runs. Register it in the IDE and it answers “Hello, IDE!”. Everything else — the LLM, tools, permissions — is ordinary Python inside prompt(). That is what we add live.

## 26. Build your own agent, plug it into the IDE

`#/live-1` · Live coding · 01

Reference solution: projects/project-1 · Fallback if the model API misbehaves: prepared project, scripted LLM. — 10 minutes. Start from the empty project, drive the IDE’s own agent to write the code (vibe-coding), keep stdout clean. Checkpoints: handshake test passes → first streamed answer in the IDE → first permission dialog → first diff. If model access fails, switch to the prepared project-1 and the scripted LLM (MYAGENT_PROVIDER=fake).

## 27. What the IDE gives you for free

`#/free` · After live 01 · zero IDE plugin code

Four clicks. Nothing on this slide was written by us. That is the “build once” dividend.

## 28. IDE intelligence makes your agent more efficient

`#/intelligence` · 04 · Code intelligence and skills

Transition to the ROI part. The agent now works; next we make it efficient.

## 29. Agents are inefficient because they lack codebase understanding

`#/blind` · 04 · Codebase understanding

One point per click. These are reasons to give agents IDE tools, not benchmark results.

## 30. Refactoring illustrated: one rename, every reference.

`#/refactor` · 04 · Code intelligence · a refactoring trace

Nine clicks. File tools: find, grep, 100 edits (the counter animates), a build failure on a missed usage, fix, rebuild — 105 calls. IDE intelligence: resolve the symbol, one rename — 2 calls. Illustrative, not a benchmark; tests and review still apply.

## 31. Three doors into the IDE

`#/how-ide` · 04 · How the IDE hands intelligence to any agent

Three clicks. Door one is a protocol feature (mcpServers), door two is a file format, door three is the content model. Point to the Netflix session for the numbers.

## 32. Tools, skills, guardrails

`#/tools-skills` · 04 · Skills · procedural knowledge

Three clicks. A Markdown file cannot create a missing tool or grant a permission; it tells the model how to use what it has.

## 33. Claude-format skills: SKILL.md

`#/skill-format` · 04 · Skills · the format we will load

Left: the layout. Right: the frontmatter the loader reads, then the body the model reads only when the skill is selected. The IDE already serves this format to Claude Code and Codex; our agent reads the same directories.

## 34. How an agent debugs with the IDE

`#/ij-debugger` · 04 · Skills · ij-debugger

Four clicks. This is the skill we will give our Python agent. The tools come from door one (the IDE’s MCP server); the procedure comes from door two (the skill).

## 35. Two processes, one IDE

`#/self-debug` · 04 · Debugging the agent with the agent

Three clicks. The agent in the chat is the investigator; the target is the same code under a test run configuration. Deterministic bug, deterministic test.

## 36. Skills + IDE tools, then debug the agent

`#/live-2` · Live coding · 02

Reference solution: projects/project-2 · the bug and the script: project-2/demo/ — 10 minutes. Checkpoints: IDE tools listed in a tool call → ij-debugger visible as /ij-debugger in the chat → red test → debugger session from the chat → green test. Fallback: apply the prepared patch and show the captured debugger transcript, clearly labelled as captured.

## 37. ACP for multi-agent workflows

`#/multi` · 05 · Multi-agent workflows

Transition: the agent is efficient; now it stops working alone.

## 38. An agent can also be an ACP client.

`#/agent-as-client` · 05 · Agent-to-agent over ACP

Two clicks. Everywhere else in this workshop we are the agent; in the orchestrator we are also the client — spawning adapters as subprocesses exactly like the IDE spawns us. Permissions from the children are brokered back into the IDE’s dialog.

## 39. Assign roles by fit, not by brand

`#/roles-wf` · 05 · Roles in the workflow

Three clicks. Role examples, not a ranking. Swap any box for Gemini CLI, Junie or a local model and the workflow does not change.

## 40. The workflow

`#/workflow` · 05 · Implement → verify → repair

Four clicks. Verification is real: commands exit zero, review findings are empty. The loop must terminate: max repairs, timeouts, explicit blockers.

## 41. Task inputs, outputs and control

`#/contract` · 05 · The handoff

Three clicks. Child summaries never count as evidence; the orchestrator re-runs the checks.

## 42. Show the children, not a wall of text

`#/subagents` · 05 · Subagents in ACP · stabilized 20 Nov 2026

Three clicks. Before this, orchestrators flattened everything into one transcript. Now each child is a session the IDE can render as a tree with its own status and controls.

## 43. Build the orchestrator

`#/live-3` · Live coding · 03

Reference solution: projects/project-3 · scripted workers for rehearsal: MYAGENT_WORKER_CMD=… — 8 minutes. Checkpoints: /agents lists the three; /delegate codex works; /workflow runs the loop with one deliberately failing test; children appear as a tree. Fallback: run the workflow with the scripted worker from the tests.

## 44. What you take home

`#/close` · Open agents, real ROI

Three clicks, 30 seconds, then questions. Return here after live 03.

## 45. Thank you

`#/thanks` · end

Questions. QR goes to the ACP site.

## 46. References

`#/references` · Appendix · reading list

Appendix. Checked on 4 December 2026.


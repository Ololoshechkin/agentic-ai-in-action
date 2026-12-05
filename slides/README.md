# Open Agents, Real ROI — slides

Workshop deck for *Agentic AI in Action: From UAE Vision to Production Reality* (pre-GITEX, DMCC AI Centre
with JetBrains and Google for Developers, SO/ Uptown Dubai, 6 December 2026). 60 minutes, three live-coding blocks.

Open `index.html` in a browser. No build step, no network: reveal.js is vendored in `vendor/reveal/`,
logos and pictures are in `assets/`.

## Presenting

- Click, `→` or `Space`: next build step. Every build is a real slide, so URLs and the PDF agree.
- `N`: speaker notes panel (keep it on the laptop screen). `Esc`: overview. `F`: fullscreen. `B`: black screen for demos.
- Named links jump to a topic: `index.html#/live-1`, `#/live-2`, `#/live-3`, `#/close`, `#/wire`, `#/openclaw`.
  Builds use `#/<id>-step-<n>`.
- PDF: open `index.html?print-pdf` in Chrome and print to PDF with backgrounds on.

## Running order (60 minutes)

| Segment | Slides | Minutes |
|---|---|---|
| Opening, plan, the problem (N × M, lock-in) | `title` → `why-not-sdk` | 0–5 |
| ACP: what, who uses it, OpenClaw, ACP vs MCP vs A2A | `acp` → `jobs` | 5–12 |
| Protocol basics: transport, roles, flow, events, tool calls, permissions, schema, code | `basics` → `minimal` | 12–20 |
| **Live 01** — build the agent, plug it into the IDE · what the IDE gives for free | `live-1`, `free` | 20–31 |
| Code intelligence and skills: why, refactoring trace, three doors, ij-debugger | `intelligence` → `self-debug` | 31–37 |
| **Live 02** — IDE tools + skills, debug the agent with ij-debugger | `live-2` | 37–47 |
| Multi-agent: agent as client, roles, workflow, handoff, subagents | `multi` → `subagents` | 47–51 |
| **Live 03** — the orchestrator | `live-3` | 51–58 |
| Close and questions | `close`, `thanks` | 58–60 |

## Editing

Everything is in `index.html`:

1. **Helpers and diagrams** at the top of the script: SVG primitives, the client × agent matrix, the
   transport, building-blocks, setup, sequence, workflow and subagent diagrams, the refactoring trace.
2. **`deck`** — the content, one object per topic. `type` picks the layout (`title`, `about`, `section`,
   `statement`, `bullets`, `cards`, `compare`, `matrix`, `diagram`, `sequence`, `code`, `table`, `product`,
   `wall`, `illustration`, `html`, `end`). Common fields: `id`, `kicker`, `title`, `lead`, `notes`,
   `kind` (extra CSS class), `build: false` (no step-by-step), `buildMode: 'focus'` (one item at a time).
   Text fields are HTML.
3. **Renderers** — one function per type; add a type by adding a function and its CSS.
4. **Builder** — expands topics into one physical slide per build step (rows, cards, `data-step` elements,
   `<g data-step>` groups in SVG), scopes SVG ids per slide, wires the counter, notes and click-to-advance.

Adding a bullet means adding one `{t, d}` item; adding a slide means adding one object.

## Sources checked on 4 December 2026

- ACP docs and schema from the local `agent-client-protocol` checkout: protocol v1 pages, the v2 Preview
  announcement (20 Nov 2026), subagents and plan operations stabilised the same day, SDK 1.0 releases (June 2026).
- Ecosystem counts and the OpenClaw star count are from the October 2026 AI Tinkerers deck (same source files
  for the logos); they are labelled with that date on the slides.
- OpenClaw's reasons for ACP and the `/acp spawn` flow: docs.openclaw.ai/tools/acp-agents and the acpx author's
  post "Telegram/Discord is my IDE".
- The IDE's MCP server command and `_meta.additionalRoots` come from the IDE's own ACP logs on the demo machine.
- The Netflix 20–30% figure is as published in the event agenda (the 12:15 case study).
- The refactoring trace is the illustrative sequence from the earlier internal deck with generic IDE labels;
  it is not a measurement.

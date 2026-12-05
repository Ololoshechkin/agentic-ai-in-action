# How Netflix Made AI Coding Agents 20–30% More Efficient with JetBrains — stage cut

The 15–20 minute keynote for technology business leaders and senior developers (pre-GITEX, Dubai). 32 slides, 54 click steps.
Same framework as `../netflix-keynote-gitex/` (one `deck` array in `index.html`, the same builder and CSS) plus several
slide types of its own, listed under Editing. The title slide and the closing slide are the full deck’s, unchanged.

## Presenting

Open `index.html` in a browser. No server or network needed; Reveal.js is vendored in `vendor/reveal/`,
the Netflix wordmark, Paul Bakker’s photo and the JetBrains Modul font sit next to it.

- `→` / `Space` next step, `←` back
- `Esc` slide overview, `F` fullscreen
- `index.html#/12` jumps to a slide

Slides carry a title and a visual, not the script: the talk track stays with the speaker. Bullets, cards and stat tiles
reveal one item per step; the diagrams reveal with clicks inside the slide.

## The plot

1. **The problem** (`01`): “What’s wrong with popular public benchmarks?” as three short cards (small codebases,
   open-source projects, short inexpensive tasks); a diagram of a benchmark project against a real one (the same context
   window over each, then proprietary libraries, build setup, internal API contracts); the Netflix statement; Paul
   Bakker’s quote; the JAR pipeline diagram (100s of JAR dependencies, read each, unpack each with 100 dots filling in,
   decompile, and only then the actual work).
2. **The solution** (`02`): what JetBrains prepared (engine, headless, LSP); the three pillars (index for code
   navigation, refactorings, runtime information); the refactoring trace, eight clicks, ported from
   `ide-cli-pitch/index.html`; why LSP is not the interface an agent needs; Aleksey Stukalov’s quote; Netflix’s harness.
3. **The experiment** (`03`): Paul Bakker on the benchmark; a “Netflix results” divider; the 20–30% / ~65% hero with the
   quote on click; by task type; by configuration.
4. **Our own check** (`04`): “JetBrains’ own results on our internal codebase”; the how-we-measured slide in the layout
   of `ide-cli-pitch/openai-gtm/index.html` (four number tiles, four task-source cards); the Codex results. No GTM
   material and no agent-versus-agent ranking.
5. **What it means** (`05`): the ROI arithmetic; the Fortune headline about Uber
   shown as an article in a browser window.
6. **IDE CLI** (`06`): the “where software development is heading” illustration (IDE, then coding agents, then headless and cloud, with the engine band stretching under all three); the booth statement; the chips and the implication chain; the product diagram (LSPs, Code Engine,
   Harness, revealed bottom-up); the design-partner invitation; the case-study link.

Dropped against the first version of this cut: the JAR bullets, the “before the actual coding” statement, the “What
Netflix put to the test” cards and “How to read the numbers”.

Note on the pillars slide: the public case study covers code navigation through the LSP only. Refactorings and runtime
information are JetBrains’ own framing of the engine, not something the case study reports Netflix testing.

## Sources

Everything Netflix traces to the public case study (JetBrains AI Blog, Anastasia Kazakova, 15 October 2026,
`jb.gg/netflix-case`; local copy in the `ide-cli-pitch` checkout at `design-partners/netflix.md`). The problem bullets,
the refactoring line and the ROI tile texts come from the pitch deck and the internal EAP post, as in the full deck. The
trace observation (“agents kept unpacking dependencies the IDE engine had already indexed”) comes from the design-partner
evaluation overview. The benchmark critique and the Netflix narrative in section 01 are the speaker’s own framing.

Added for this cut:

- JetBrains’ own Codex experiment: `ide-cli-pitch/openai-gtm/index.html` (tasks, task sources, models, runs, tokens per
  task, results). Its GTM proposal, next steps and “better than any other agent” claims are deliberately not used.
- Uber: “Uber burned through its entire 2026 AI budget in four months. Now its COO is questioning whether it’s worth
  it”, Jake Angelo, Fortune, 26 May 2026, as syndicated on Yahoo Finance:
  https://finance.yahoo.com/sectors/technology/articles/uber-burned-entire-2026-ai-180347400.html

Still left out: the Netflix dashboard figures from the internal EAP post (NDA).

## Editing

Edit the objects in the `deck` array; the slide types and their fields are documented in the comment above it. Text
fields take inline HTML; `<em>` inside a title renders in the JetBrains gradient; `netflix: true` adds the red wordmark.
Types that exist only in this deck:

- `cards` with `reveal: true, big: true`: whole cards appear one per click, numbered, with a short line each.
- `compare`: the benchmark-versus-real-project SVG (`COMPARE_ART`); the real project, then its three boxes, on click.
- `pipeline`: boxes joined by arrows, one per click; `dots: 100` adds the filling dot grid, `cls: 'danger'` the red box,
  `loop` the bracket under the middle steps.
- `illustration`: an art function drawn once per stage (`stages: 8` for the refactoring trace).
- `measure`: number tiles on top, a label, then cards.
- `article`: a headline inside a browser-window mock; wrap the part to highlight in `<mark>`.
- `surfaces`: the three-era illustration (`SURFACES_ART`).
- `product`: the IDE CLI layers SVG (`PRODUCT_ART`).
- `flow`: the harness schema; a group with `fragment: n` appears on click n and shows its `gap` text until then.
- `chainx`: the chips appear one per click, then the chain slides in above them with arrows drawing in.

Keep gradient text to titles, the hero and the stat tiles: Chrome’s PDF export corrupts gradient-clipped text inside
table cells and small boxes.

## PDF export

    node export-pdf.mjs

Writes `How-Netflix-Made-AI-Coding-Agents-More-Efficient-with-JetBrains-stage.pdf` (one page per slide; progressive
sequences and in-slide clicks in their final state) and prints an overflow report; any slide marked `OVERFLOW` needs
trimming. Needs Node 22+ and Google Chrome; no npm packages.

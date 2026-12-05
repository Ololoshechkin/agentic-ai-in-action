# Live coding 02 — hunt a Java bug with the agent and `ij-debugger`

A rehearsed, deterministic bug for the debugging part of the session. The agent in the IDE chat
(this project, registered as *Gitex Agent With Skills*) loads the IDE's bundled `ij-debugger` skill and
drives the IDE debugger through the IDE's MCP tool `execute_tool` to find the bug in a **separate
process**: the JUnit test run.

## The project

`demo/pricing` is a small Java 17 / Maven checkout pricing engine. An `Order` is priced by the
`PricingEngine`, which lets every `PricingRule` from the `RuleRegistry` adjust the running total.
`Shop.defaultRules()` registers the rules in the order they must run: `gold-tier` (−10 % for GOLD
customers), `welcome-coupon` (a flat −5.00 for the code `WELCOME5`), `vat` (+20 %). Discounts first, VAT last.

## The bug

`RuleRegistry` keeps the rules in a `HashMap<String, PricingRule>` and `inOrder()` returns `byName.values()`.
A `HashMap` iterates in bucket order, not insertion order. For these three names the order is
`vat → welcome-coupon → gold-tier` — `String.hashCode` is specified, so it is the same on every machine and
every run. VAT is added before the flat coupon comes off, so every order with a coupon is priced wrong:

| Test | Expected | Actual |
|---|---|---|
| `standardCustomerPaysVatOnTheSubtotal` | 144.00 | 144.00 ✓ |
| `goldCustomerGetsTenPercentOffBeforeVat` | 129.60 | 129.60 ✓ — percentages commute, so the wrong order hides |
| `couponIsTakenOffBeforeVat` | 138.00 | **139.00** |
| `goldCustomerWithCouponIsDiscountedBeforeVat` | 123.60 | **125.10** |

Why it is a debugger bug: the code *says* "applied in the order they were registered" (the javadoc, the
comment in `Shop`), and no line in the diff shows another order. The actual order is a runtime fact. One
non-suspending logpoint on the rule loop in `PricingEngine.price()` and one debug run of a failing test print the
real sequence — `vat -> 144.00`, `welcome-coupon -> 139.00`, `gold-tier -> 125.10` — which is exactly the
`ij-debugger` procedure: logpoints first, run once, drain the events, map them back to source.

Fix: `LinkedHashMap` (one import, one word — `demo/fix.patch`), or sort the rules by an explicit priority.

## Script

1. Before the session: `cp -R demo/pricing ~/tmp/pricing-demo`, open that folder in IntelliJ IDEA, trust it and let
   Maven import it (JDK 17+, JUnit 5.12.2 is in `~/.m2`). The IDE's MCP server only serves projects that are open.
   Opening from a terminal with the IDE's own launcher (`idea ~/tmp/pricing-demo`) skips the *New Window?* question;
   the trust dialog only disappears if the copy sits under a trusted folder (Settings → Trusted Locations, e.g. `~/IdeaProjects`).
   Run `PricingEngineTest` once from the gutter → **2 of 4 fail**. Check that the agent is registered
   (`../acp.json.example`) and the IDE MCP server is on for it (`"use_idea_mcp": true` in `~/.jetbrains/acp.json`).
2. Pick the agent in the chat. Mode **Build** asks once per `execute_tool`, `write_file` and `run_command` call —
   choose *Always allow* on the first `execute_tool` card, or use **Brave** to skip the dialogs. Type:

   ```
   /ij-debugger Two tests in PricingEngineTest fail: couponIsTakenOffBeforeVat expects 138.00 but gets 139.00,
   and goldCustomerWithCouponIsDiscountedBeforeVat expects 123.60 but gets 125.10.
   Find the root cause with the debugger, fix it, and re-run the tests.
   ```

3. What should happen (each step is a tool-call card in the chat):
   - the skill body is injected; the agent reads `reference/tools.md` of the skill, the test and the engine;
   - `execute_tool` → `xdebug_get_debugger_status` (no session yet);
   - `execute_tool` → `xdebug_set_breakpoints --breakpoints '[{"filePath":"src/main/java/com/example/pricing/PricingEngine.java","line":22,"logExpression":"rule.name() + \" -> \" + running","suspendPolicy":"NONE"}]'`
     — one or two non-suspending logpoints inside `PricingEngine.price`; line 19 (the `for`, logging `rules.inOrder()`)
     and line 20 (before `apply`) work as well, every variable is in scope there;
   - `execute_tool` → `xdebug_start_debugger_session --filePath src/test/java/com/example/pricing/PricingEngineTest.java --line 41`
     (the failing test; permission dialog: allow; it ends with exit code 255 because the assertion fails);
   - `execute_tool` → `xdebug_control_session --action DRAIN_EVENTS` → the logpoint lines, in hash order:
     `vat … 120.00 -> 144.00`, `welcome-coupon … 144.00 -> 139.00`, `gold-tier … 139.00 -> 125.10`;
   - conclusion: `RuleRegistry` uses a `HashMap`; `write_file src/main/java/com/example/pricing/RuleRegistry.java` → `LinkedHashMap`;
   - `xdebug_remove_breakpoints '[{"owner":"agent"}]'` cleanup, then `run_command mvn -q test` (or `execute_tool` →
     `execute_run_configuration --filePath src/test/java/com/example/pricing/PricingEngineTest.java --line 8`) → 4 passed;
     a report with the evidence.

## Rehearsing without the chat UI

`demo/rehearse.py` plays the IDE for the agent: it launches `run.sh` with the acp.json entry's env, passes the IDE's
MCP server and skill root with `session/new`, clicks *Allow* on every permission request and records everything to
`/tmp/acp-rehearsal/<timestamp>/` (`log.txt`, `transcript.jsonl`, `final_answer.md`, `summary.json`). The copy must be
open in IntelliJ IDEA and at least one AI chat must be open somewhere: the script borrows the IDE MCP server's port and
token from a live `idea stdioMcpServer` process. Tokens differ in what they see — only the ones minted for the IDE's AI
chat (`IJ_MCP_LAUNCH_ORIGIN=air-chat`) carry the `xdebug_*` commands, so the script probes each candidate with
`xdebug_get_debugger_status` and keeps the first that answers. It exits 0 only if a debugger session was started *and*
`mvn -q test` is green afterwards:

```bash
cd projects/project-2 && .venv/bin/python demo/rehearse.py ~/tmp/pricing-demo
```

## Fallbacks

- If the model wanders, give it the location: *"Put a logpoint on the loop in `PricingEngine.price` that logs
  `rule.name()` and the running total, debug `goldCustomerWithCouponIsDiscountedBeforeVat`, and drain the events."*
- If `/skills` shows no `jetbrains_air_ide` server: the IDE MCP server is off for custom agents (`use_idea_mcp`), or
  the chat's project is not the one the agent works in — the server answers only for open projects.
- If the debug session fails to start: the Maven import has not finished (no run points in the test file yet) or the
  project has no JDK; fix that in the IDE and ask the agent to retry.
- Worst case, apply the fix by hand and say so: `patch -d ~/tmp/pricing-demo -p1 < demo/fix.patch`.
- Another take: delete `~/tmp/pricing-demo` and copy again.

## Rehearsal log

Headless run on 5 December 2026 with `demo/rehearse.py` (IntelliJ IDEA 2026.3 build 263.7307, agent model
`claude-opus-5-5`, workspace `~/IdeaProjects/pricing-demo-rehearsal`, a copy of `demo/pricing` opened in the IDE).
Verdict **PASS**: 80 s wall clock, 20 tool calls, 9 permission dialogs (every `execute_tool`, `write_file` and
`run_command` call in Build mode). Artifacts: `/tmp/acp-rehearsal/20261205-035909/`.

| t | Card | What happened |
|---|------|---------------|
| 8 s | `/ij-debugger …` | skill body injected; `search` and `read_file` of the test, the engine, `RuleRegistry`, `Shop`, plus the skill's `reference/tools.md` and two `reference/tools/xdebug_*.md` |
| 36 s | `execute_tool xdebug_get_debugger_status` | `{"sessions":[]}`; then `xdebug_list_breakpoints` → only the IDE's default exception breakpoints |
| 41 s | `execute_tool xdebug_set_breakpoints` | two non-suspending logpoints in `PricingEngine.java`: line 19 `"inOrder=" + rules.inOrder().stream().map(PricingRule::name).toList()` and line 22 `order.customer().name() + " " + rule.name() + ": " + before + " -> " + running` → `bp#1`, `bp#2` |
| 45 s | `execute_tool xdebug_start_debugger_session --filePath src/test/java/com/example/pricing/PricingEngineTest.java --line 41 --graceWaitMs 5000` | session `1127` ran `goldCustomerWithCouponIsDiscountedBeforeVat`; state `stopped`, exit code 255 (the assertion failed, as expected) |
| 58 s | `execute_tool xdebug_control_session --action DRAIN_EVENTS --sessionId 1127` | `inOrder=[vat, welcome-coupon, gold-tier]`, `Alice vat: 120.00 -> 144.00`, `Alice welcome-coupon: 144.00 -> 139.00`, `Alice gold-tier: 139.00 -> 125.10` |
| 66 s | `write_file src/main/java/com/example/pricing/RuleRegistry.java` | `HashMap` → `LinkedHashMap` plus a one-line comment; `xdebug_remove_breakpoints '[{"owner":"agent"}]'` removed both logpoints |
| 71 s | `run_command mvn -q test -Dtest=PricingEngineTest` | exit 0; `cat target/surefire-reports/*PricingEngineTest.txt` → `Tests run: 4, Failures: 0` |
| 85 s | final answer | root cause, the four logpoint lines as evidence, why `goldCustomerGetsTenPercentOffBeforeVat` passed anyway, the fix |

The first attempt the same night finished green in 64 s **without the debugger**, which is what the demo must not
look like: the IDE MCP token the script had borrowed came from a non-chat session and answered
`Tool 'xdebug_get_debugger_status' not found` to every IDE command, so the agent compiled a throwaway `Probe.java`
with `run_command` instead; and `read_file` refused the skill's reference files because they sit outside the
workspace. Both are fixed: `rehearse.py` probes the token first, and the agent's `Workspace` treats skill directories
as readable. In the chat UI the IDE passes its own chat token, which carries the debugger tools.

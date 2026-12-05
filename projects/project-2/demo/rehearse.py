"""Headless rehearsal of the ij-debugger demo: play IntelliJ IDEA for the project-2 agent.

What the IDE does for an ACP agent, this script does too:
- launches the agent's `run.sh` with ONLY the env of its `~/.jetbrains/acp.json` entry (plus PATH/HOME),
- passes the IDE's own MCP server (`idea stdioMcpServer`) and the IDE skill root with `session/new`,
- answers every permission request with "Allow once" (Build mode with a user who clicks Allow),
- records all session updates and verifies the workspace afterwards (`mvn -q test`, the diff).

The IDE's MCP server only serves projects that are open in the IDE, and its stdio proxy needs the port and a
token that the IDE mints per agent session. We borrow them from a live `idea stdioMcpServer` process (its env is
readable with `ps -Eww`). Not every token sees the same tools: the ones the IDE mints for its AI chat sessions
(`IJ_MCP_LAUNCH_ORIGIN=air-chat`) expose the full `execute_tool` router with the `xdebug_*` commands, others only
a `monitor_*` set. So each candidate is tried with `xdebug_get_debugger_status` first. Open the workspace in
IntelliJ IDEA and have at least one AI chat open anywhere.

    cd projects/project-2
    .venv/bin/python demo/rehearse.py ~/tmp/pricing-demo            # the BUG.md prompt
    .venv/bin/python demo/rehearse.py ~/tmp/pricing-demo "/skills"  # any prompt, e.g. just the overview
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from acp import PROTOCOL_VERSION, Client, spawn_agent_process
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    EnvVariable,
    Implementation,
    McpServerStdio,
    RequestPermissionResponse,
    TextContentBlock,
)

ENTRY = os.environ.get("REHEARSE_ACP_ENTRY", "Gitex Agent With Skills")  # the agent's name in ~/.jetbrains/acp.json
IDEA = os.environ.get("REHEARSE_IDEA", "/Users/Vadim.Briliantov/Applications/IntelliJ IDEA Ultimate.app/Contents/MacOS/idea")
SKILL_ROOTS = sorted(glob.glob(str(Path.home() / "Library/Caches/JetBrains/IntelliJIdea*/air/skill-views/claude")))
PROMPT_TIMEOUT = 1800
DEFAULT_PROMPT = (
    "/ij-debugger Two tests in PricingEngineTest fail: couponIsTakenOffBeforeVat expects 138.00 but gets 139.00, "
    "and goldCustomerWithCouponIsDiscountedBeforeVat expects 123.60 but gets 125.10. "
    "Find the root cause with the debugger, fix it, and re-run the tests."
)


def ide_mcp_candidates() -> list[tuple[str, str]]:
    """(port, token) pairs of live `idea stdioMcpServer` processes, AI-chat ones first."""
    pids = subprocess.run(["pgrep", "-f", "idea stdioMcpServer"], capture_output=True, text=True).stdout.split()
    seen: dict[tuple[str, str], bool] = {}
    for pid in pids:
        out = subprocess.run(["ps", "-Eww", "-o", "command=", "-p", pid], capture_output=True, text=True).stdout
        env = dict(tok.split("=", 1) for tok in out.split() if tok.startswith("IJ_MCP_"))
        if env.get("IJ_MCP_SERVER_PORT") and env.get("IJ_MCP_AUTH_TOKEN"):
            key = (env["IJ_MCP_SERVER_PORT"], env["IJ_MCP_AUTH_TOKEN"])
            seen[key] = seen.get(key, False) or env.get("IJ_MCP_LAUNCH_ORIGIN") == "air-chat"
    return sorted(seen, key=lambda k: not seen[k])


async def ide_mcp_port_and_token(workspace: str, log) -> tuple[str, str]:
    """The first borrowed token whose router answers `xdebug_get_debugger_status` for the workspace."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    candidates = ide_mcp_candidates()
    if not candidates:
        raise SystemExit("No live `idea stdioMcpServer` process: open an AI chat in IntelliJ IDEA first.")
    for port, token in candidates:
        env = {"IJ_MCP_SERVER_PROJECT_PATH": workspace, "IJ_MCP_SERVER_PORT": port, "IJ_MCP_AUTH_TOKEN": token, "IJ_MCP_LAUNCH_ORIGIN": "air-chat"}
        params = StdioServerParameters(command=IDEA, args=["stdioMcpServer"], env=env, cwd=workspace)
        try:
            async with stdio_client(params, errlog=subprocess.DEVNULL) as (read, write), ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), 30)
                res = await asyncio.wait_for(session.call_tool("execute_tool", {"command": "xdebug_get_debugger_status"}), 60)
                text = " ".join(c.text for c in res.content if getattr(c, "type", None) == "text")
        except Exception as e:  # noqa: BLE001 - try the next token
            log(f"IDE token {token[:8]}…: {type(e).__name__}: {str(e)[:80]}")
            continue
        if res.is_error:
            log(f"IDE token {token[:8]}…: no debugger tools ({text[:60]})")
            continue
        log(f"IDE token {token[:8]}…: debugger reachable, status {text[:80]}")
        return port, token
    raise SystemExit(f"No IDE MCP token reaches the debugger tools for {workspace}. Is the project open in IntelliJ IDEA?")


class Recorder(Client):
    """Records what the IDE would show: text, tool-call cards, permission dialogs."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.transcript = open(run_dir / "transcript.jsonl", "w", encoding="utf-8")
        self.log = open(run_dir / "log.txt", "w", encoding="utf-8")
        self.permissions: list[str] = []
        self.tool_calls: list[dict] = []
        self.text: list[str] = []
        self.commands: list[str] = []
        self._in_text = False
        self.t0 = time.time()

    def out(self, line: str) -> None:
        if self._in_text:
            self.log.write("\n")
            self._in_text = False
        stamp = f"[{time.time() - self.t0:6.1f}s] "
        self.log.write(stamp + line + "\n")
        self.log.flush()
        print(stamp + line, flush=True)

    async def request_permission(self, session_id, tool_call, options, **kwargs):
        self.permissions.append(tool_call.title)
        self.out(f"PERMISSION  {tool_call.title}  -> allow_once")
        option = next(o for o in options if o.kind == "allow_once")
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id=option.option_id))

    async def session_update(self, session_id, update, **kwargs):
        self.transcript.write(json.dumps({"t": round(time.time() - self.t0, 2), "update": update.model_dump(mode="json")}) + "\n")
        self.transcript.flush()
        kind = update.session_update
        if kind == "agent_message_chunk":
            chunk = update.content.text
            self.text.append(chunk)
            if not self._in_text:
                self.log.write(f"[{time.time() - self.t0:6.1f}s] AGENT: ")
                self._in_text = True
            self.log.write(chunk)
            self.log.flush()
        elif kind == "tool_call":
            raw = update.raw_input or {}
            self.tool_calls.append({"name": update.name, "kind": update.kind, "title": update.title, "input": raw})
            self.out(f"TOOL  {update.name} [{update.kind}]  {json.dumps(raw)[:500]}")
        elif kind == "tool_call_update":
            if update.status in ("completed", "failed"):
                self.out(f"   -> {update.status}: {str(update.raw_output or '')[:700].replace(chr(10), ' | ')}")
        elif kind == "available_commands_update":
            self.commands = [c.name for c in update.available_commands]
            self.out("COMMANDS  " + ", ".join(self.commands))


async def rehearse(workspace: str, prompt_text: str) -> int:
    run_dir = Path(os.environ.get("REHEARSE_RUN_DIR", "/tmp/acp-rehearsal")) / time.strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    entry = json.loads((Path.home() / ".jetbrains/acp.json").read_text())["agent_servers"][ENTRY]
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": os.environ["HOME"], "LANG": "en_US.UTF-8", **entry["env"]}
    for passthrough in ("TMPDIR", "JAVA_HOME"):
        if os.environ.get(passthrough):
            env[passthrough] = os.environ[passthrough]
    rec = Recorder(run_dir)
    port, token = await ide_mcp_port_and_token(workspace, rec.out)
    ide_server = McpServerStdio(
        name="jetbrains_air_ide", command=IDEA, args=["stdioMcpServer"],
        env=[EnvVariable(name="IJ_MCP_SERVER_PROJECT_PATH", value=workspace), EnvVariable(name="IJ_MCP_SERVER_PORT", value=port),
             EnvVariable(name="IJ_MCP_AUTH_TOKEN", value=token), EnvVariable(name="IJ_MCP_LAUNCH_ORIGIN", value="air-chat")],
    )
    rec.out(f"run dir {run_dir} | agent '{ENTRY}' = {entry['command']} | model {entry['env'].get('MYAGENT_MODEL', 'default')} | workspace {workspace}")

    async with spawn_agent_process(rec, entry["command"], *entry["args"], env=env, cwd=workspace) as (conn, _proc):
        init = await asyncio.wait_for(
            conn.initialize(protocol_version=PROTOCOL_VERSION, client_capabilities=ClientCapabilities(), client_info=Implementation(name="rehearsal-ide", version="0")), 60)
        rec.out(f"initialize ok: {init.agent_info.name} {init.agent_info.version}, protocol {init.protocol_version}")
        session = await asyncio.wait_for(conn.new_session(cwd=workspace, mcp_servers=[ide_server], additionalRoots=SKILL_ROOTS), 120)
        sid = session.session_id
        rec.out(f"session {sid} mode={session.modes.current_mode_id}")
        await asyncio.sleep(1.5)  # the commands update follows the session/new response
        if prompt_text.strip() != "/skills":
            await asyncio.wait_for(conn.prompt(session_id=sid, prompt=[TextContentBlock(text="/skills")]), 60)
            rec.out("---- /skills answered above ----")
            if "ij-debugger" not in rec.commands:
                rec.out("FATAL: the ij-debugger skill was not advertised (IDE skill root not found?)")
                return 2
            rec.text.clear()
        started = time.time()
        response = await asyncio.wait_for(conn.prompt(session_id=sid, prompt=[TextContentBlock(text=prompt_text)]), PROMPT_TIMEOUT)
        rec.out(f"PROMPT DONE stop_reason={response.stop_reason} in {time.time() - started:.0f}s")

    ide_commands = [c["input"].get("command", "") for c in rec.tool_calls if c["name"].endswith("execute_tool")]
    summary = {
        "run_dir": str(run_dir), "stop_reason": response.stop_reason, "seconds": round(time.time() - started),
        "tool_calls": len(rec.tool_calls), "permissions": len(rec.permissions),
        "ide_commands": [c.split()[0] for c in ide_commands if c],
        "logpoints_set": any("xdebug_set_breakpoints" in c for c in ide_commands),
        "debug_session_started": any("xdebug_start_debugger_session" in c for c in ide_commands),
        "events_drained": any("DRAIN_EVENTS" in c for c in ide_commands),
        "files_written": [c["input"].get("path") for c in rec.tool_calls if c["name"] == "write_file"],
    }
    if (Path(workspace) / "pom.xml").is_file():
        mvn = subprocess.run(["mvn", "-q", "test"], cwd=workspace, capture_output=True, text=True, env={**os.environ, "PATH": env["PATH"]})
        summary["mvn_test_exit"] = mvn.returncode
        summary["mvn_tail"] = (mvn.stdout + mvn.stderr)[-600:]
    problems = []
    if summary.get("mvn_test_exit", 0) != 0:
        problems.append("the tests still fail")
    if not summary["debug_session_started"]:
        problems.append("the agent never started a debugger session (xdebug_start_debugger_session)")
    summary["verdict"] = "PASS: the debugger was used and the tests are green" if not problems else "FAIL: " + "; ".join(problems)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    (run_dir / "final_answer.md").write_text("".join(rec.text))
    print("\n==== SUMMARY ====\n" + json.dumps(summary, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(asyncio.run(rehearse(str(Path(sys.argv[1]).expanduser().resolve()), " ".join(sys.argv[2:]) or DEFAULT_PROMPT)))

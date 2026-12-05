"""Mount the client's MCP servers as tools for the model.

The client passes MCP servers with ``session/new``. IntelliJ IDEA passes its
own server - ``idea stdioMcpServer`` with the project path, port and token in
``env`` - and that is where code intelligence comes from: symbol search,
usages, refactorings, run configurations, the debugger. We connect, list the
tools and offer them to the model next to our own. The IDE then sees its own
tools come back as tool calls in the chat.

Each connection runs in its own task: the MCP client library's context
managers must be entered and exited by the same task.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from .llm import ToolSpec

log = logging.getLogger(__name__)

CONNECT_TIMEOUT = 30.0
CALL_TIMEOUT = 600.0  # debugger sessions can legitimately take a while

# Rough presentation category for a tool we know only by name.
_READ = re.compile(r"(^|_)(get|list|find|search|read|show|describe|status|lookup|query|resolve)(_|$)")
_EXECUTE = re.compile(r"(^|_)(run|execute|start|stop|kill|attach|control|debug|set|write|create|delete|remove|rename|refactor|apply|edit|move|replace|evaluate)(_|$)")


def tool_kind(name: str) -> str:
    if _READ.search(name):
        return "search" if "search" in name or "find" in name else "read"
    if _EXECUTE.search(name):
        return "execute"
    return "other"


class McpMount:
    """One connected MCP server."""

    def __init__(self, config: Any, cwd: str) -> None:
        self.config = config
        self.cwd = cwd
        self.name = config.name
        self.session: ClientSession | None = None
        self.tools: list[Any] = []
        self._ready = asyncio.Event()
        self._closing = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._error: BaseException | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"mcp:{self.name}")
        await asyncio.wait_for(self._ready.wait(), CONNECT_TIMEOUT)
        if self._error:
            raise self._error

    async def _run(self) -> None:
        try:
            async with self._transport() as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                self.tools = (await session.list_tools()).tools
                self.session = session
                self._ready.set()
                await self._closing.wait()
        except BaseException as e:  # noqa: BLE001 - report to start() instead of dying silently
            self._error = e
            self._ready.set()

    def _transport(self):
        kind = getattr(self.config, "type", "stdio")
        if kind == "http":
            import httpx2
            from mcp.client.streamable_http import streamable_http_client

            headers = {h.name: h.value for h in self.config.headers}
            return _two_streams(streamable_http_client(self.config.url, http_client=httpx2.AsyncClient(headers=headers)))
        if kind == "sse":
            from mcp.client.sse import sse_client

            return sse_client(self.config.url, headers={h.name: h.value for h in self.config.headers})
        env = {**os.environ, **{e.name: e.value for e in self.config.env}}
        return stdio_client(StdioServerParameters(command=self.config.command, args=list(self.config.args), env=env, cwd=self.cwd))

    async def call(self, tool: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Returns (text, is_error)."""
        assert self.session is not None
        result = await asyncio.wait_for(self.session.call_tool(tool, arguments), CALL_TIMEOUT)
        parts = [c.text for c in getattr(result, "content", []) if getattr(c, "type", None) == "text"]
        structured = getattr(result, "structured_content", None)
        text = "\n".join(parts) or (str(structured) if structured is not None else "(no output)")
        return text, bool(getattr(result, "is_error", False))

    async def close(self) -> None:
        self._closing.set()
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)


class _two_streams:
    """Adapt a transport that yields more than (read, write) to the two-tuple the rest expects."""

    def __init__(self, cm):
        self.cm = cm

    async def __aenter__(self):
        streams = await self.cm.__aenter__()
        return streams[0], streams[1]

    async def __aexit__(self, *exc):
        return await self.cm.__aexit__(*exc)


@dataclass
class McpTool:
    """A server tool as offered to the model."""

    mount: McpMount
    tool: str
    kind: str
    spec: ToolSpec

    @property
    def title(self) -> str:
        return f"{self.mount.name}: {self.tool}"


def model_name(server: str, tool: str) -> str:
    """A tool name the model APIs accept: letters, digits, _ and -, at most 64 characters."""
    raw = f"{server}__{tool}"
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw)[:64]


async def mount_all(configs: list[Any], cwd: str) -> tuple[list[McpMount], dict[str, McpTool]]:
    """Connect to every server; a server that fails is logged and skipped."""
    mounts: list[McpMount] = []
    tools: dict[str, McpTool] = {}
    for config in configs:
        mount = McpMount(config, cwd)
        try:
            await mount.start()
        except Exception as e:  # noqa: BLE001
            log.warning("MCP server %r skipped: %s", mount.name, e)
            await mount.close()
            continue
        mounts.append(mount)
        for t in mount.tools:
            name = model_name(mount.name, t.name)
            schema = dict(t.input_schema or {"type": "object", "properties": {}})
            schema.setdefault("type", "object")
            tools[name] = McpTool(mount, t.name, tool_kind(t.name), ToolSpec(name, (t.description or t.name)[:1000], schema))
        log.info("MCP server %r provides %d tools", mount.name, len(mount.tools))
    return mounts, tools

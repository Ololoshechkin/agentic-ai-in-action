"""A two-tool MCP server over stdio, standing in for the IDE's server in tests."""

from mcp.server.mcpserver import MCPServer

server = MCPServer("toy-ide")


@server.tool()
def find_usages(symbol: str) -> str:
    """Find usages of a symbol in the project (resolved, not text search)."""
    return f"3 usages of {symbol}: src/a.py:10, src/b.py:22, tests/test_a.py:5"


@server.tool()
def run_configuration(name: str) -> str:
    """Run a run configuration and return its output."""
    return f"[{name}] exit code 0"


if __name__ == "__main__":
    server.run(transport="stdio")

"""The agent's hands: five small tools that act on the session's workspace.

Each tool is plain Python. ``agent.py`` wraps every call in ACP tool-call
updates (and, when the session mode requires it, a permission request) so
the IDE can show what is happening and let the user decide.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .llm import ToolSpec

SKIP_DIRS = {".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", ".idea", ".gradle", "build", "dist", "target", ".mypy_cache", ".pytest_cache"}
MAX_READ = 200_000  # characters
MAX_OUTPUT = 20_000

TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        "read_file",
        "Read a UTF-8 text file from the workspace. Returns the content with line numbers.",
        {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Path relative to the workspace root (or absolute, inside it)."}},
            "required": ["path"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        "write_file",
        "Create or overwrite a text file with the given content. Parent directories are created.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the workspace root."},
                "content": {"type": "string", "description": "The complete new file content."},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        "list_files",
        "List files and directories under a path, depth-limited. Skips VCS, virtualenv and build directories.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory to list, relative to the workspace root. Default: the root."},
                "max_depth": {"type": "integer", "description": "How deep to descend. Default 2."},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        "search",
        "Search file contents with a regular expression. Returns `path:line: text` matches.",
        {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Python regular expression."},
                "path": {"type": "string", "description": "File or directory to search. Default: the workspace root."},
                "max_results": {"type": "integer", "description": "Default 100."},
            },
            "required": ["pattern"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        "run_command",
        "Run a shell command in the workspace root and return its combined output and exit code.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command, e.g. `pytest -q`."},
                "timeout_seconds": {"type": "integer", "description": "Kill the command after this long. Default 120."},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
    ),
]

# How the IDE should draw each tool, and which ones need the user's approval.
TOOL_KIND = {"read_file": "read", "write_file": "edit", "list_files": "read", "search": "search", "run_command": "execute"}
NEEDS_PERMISSION = {"write_file", "run_command"}


@dataclass
class Workspace:
    """The directory the session works in, plus what may be read (never written) outside it:
    files the user explicitly attached and the directories of the session's skills, whose
    SKILL.md tells the model to read the reference files next to it."""

    root: Path
    attached: set[Path] = field(default_factory=set)
    readable_roots: set[Path] = field(default_factory=set)

    def resolve(self, path: str | None, *, writing: bool = False) -> Path:
        target = (self.root / (path or ".")).resolve()
        if _inside(target, self.root):
            return target
        if not writing and (target in self.attached or any(_inside(target, root) for root in self.readable_roots)):
            return target
        raise ValueError(f"{path!r} is outside the workspace {self.root}")


def _inside(target: Path, root: Path) -> bool:
    return target == root or root in target.parents


@dataclass
class ToolOutput:
    text: str
    is_error: bool = False
    diff: tuple[str, str | None, str] | None = None  # (path, old_text, new_text)
    locations: list[str] = field(default_factory=list)


def describe(name: str, args: dict[str, Any]) -> str:
    """A short human title for the IDE's tool-call card."""
    if name == "read_file":
        return f"Read {args.get('path', '?')}"
    if name == "write_file":
        return f"Write {args.get('path', '?')}"
    if name == "list_files":
        return f"List {args.get('path') or '.'}"
    if name == "search":
        return f"Search /{args.get('pattern', '')}/"
    if name == "run_command":
        return f"Run `{args.get('command', '')}`"
    return name


async def run_tool(ws: Workspace, name: str, args: dict[str, Any]) -> ToolOutput:
    try:
        if name == "read_file":
            return _read_file(ws, args)
        if name == "write_file":
            return _write_file(ws, args)
        if name == "list_files":
            return _list_files(ws, args)
        if name == "search":
            return _search(ws, args)
        if name == "run_command":
            return await _run_command(ws, args)
        return ToolOutput(f"Unknown tool {name!r}", is_error=True)
    except Exception as e:  # the model gets the error text and can adapt
        return ToolOutput(f"{type(e).__name__}: {e}", is_error=True)


def _read_file(ws: Workspace, args: dict[str, Any]) -> ToolOutput:
    path = ws.resolve(args["path"])
    text = path.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > MAX_READ
    lines = text[:MAX_READ].splitlines()
    numbered = "\n".join(f"{i + 1:5d}  {line}" for i, line in enumerate(lines))
    if truncated:
        numbered += f"\n… truncated at {MAX_READ} characters"
    return ToolOutput(numbered, locations=[str(path)])


def _write_file(ws: Workspace, args: dict[str, Any]) -> ToolOutput:
    path = ws.resolve(args["path"], writing=True)
    old = path.read_text(encoding="utf-8", errors="replace") if path.exists() else None
    new = str(args.get("content", ""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    verb = "Updated" if old is not None else "Created"
    return ToolOutput(f"{verb} {path} ({len(new)} characters)", diff=(str(path), old, new), locations=[str(path)])


def _list_files(ws: Workspace, args: dict[str, Any]) -> ToolOutput:
    base = ws.resolve(args.get("path"))
    max_depth = int(args.get("max_depth") or 2)
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base):
        rel = Path(dirpath).relative_to(base)
        depth = len(rel.parts)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        if depth >= max_depth:
            dirnames[:] = []
        prefix = "" if rel == Path(".") else f"{rel}/"
        out.extend(f"{prefix}{d}/" for d in dirnames)
        out.extend(f"{prefix}{f}" for f in sorted(filenames))
        if len(out) > 500:
            out.append("… more entries not shown")
            break
    return ToolOutput("\n".join(out) or "(empty)", locations=[str(base)])


def _search(ws: Workspace, args: dict[str, Any]) -> ToolOutput:
    pattern = re.compile(args["pattern"])
    base = ws.resolve(args.get("path"))
    limit = int(args.get("max_results") or 100)
    hits: list[str] = []
    files = [base] if base.is_file() else (
        Path(d) / f for d, dn, fn in os.walk(base) if not (dn.__setitem__(slice(None), [x for x in dn if x not in SKIP_DIRS])) for f in fn
    )
    for file in files:
        try:
            if file.stat().st_size > 2_000_000:
                continue
            with open(file, encoding="utf-8", errors="strict") as fh:
                for n, line in enumerate(fh, 1):
                    if pattern.search(line):
                        hits.append(f"{file.relative_to(ws.root)}:{n}: {line.rstrip()[:200]}")
                        if len(hits) >= limit:
                            return ToolOutput("\n".join(hits) + f"\n… stopped at {limit} matches")
        except (UnicodeDecodeError, OSError):
            continue  # binary or unreadable
    return ToolOutput("\n".join(hits) or "No matches.")


async def _run_command(ws: Workspace, args: dict[str, Any]) -> ToolOutput:
    command = str(args["command"])
    timeout = float(args.get("timeout_seconds") or 120)
    proc = await asyncio.create_subprocess_shell(
        command, cwd=ws.root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return ToolOutput(f"Timed out after {timeout:.0f}s: {command}", is_error=True)
    output = raw.decode("utf-8", errors="replace")
    if len(output) > MAX_OUTPUT:
        output = output[: MAX_OUTPUT // 2] + "\n… output truncated …\n" + output[-MAX_OUTPUT // 2 :]
    return ToolOutput(f"exit code {proc.returncode}\n{output}", is_error=proc.returncode != 0)

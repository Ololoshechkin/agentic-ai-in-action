"""Implement -> verify -> repair, deterministically orchestrated.

The orchestrator makes no model calls of its own here: it sends work to other
agents over ACP, runs the configured checks itself and routes failures. Worker
summaries never count as evidence; exit codes do. Repairs are bounded.

Every stage is reported to an :class:`Observer` when it starts and when it
ends, so the IDE can show which stage runs on which agent (``agent.py`` turns
that into chat lines, a plan, tool-call cards, journal entries and log lines).

Configuration lives in ``<workspace>/.myagent/workflow.json``::

    {"implementer": "codex", "repairer": "claude", "reviewer": "self",
     "checks": [{"name": "tests", "command": "pytest -q", "timeout": 300}],
     "maxRepairs": 2}

Without a file, checks are detected from the workspace (pytest, npm, go, gradle).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Protocol

from .orchestra import DelegateResult


@dataclass
class Check:
    name: str
    command: str
    timeout: int = 300


@dataclass
class WorkflowConfig:
    implementer: str = "codex"
    repairer: str = "claude"
    reviewer: str | None = "self"
    checks: list[Check] = field(default_factory=list)
    max_repairs: int = 2


@dataclass
class CheckResult:
    status: str  # pass · fail · blocked (the user did not allow the command)
    output: str


@dataclass
class Stage:
    kind: str  # implement · check · review · repair
    who: str  # an agent id, or the check's name
    outcome: str = ""  # end_turn · pass · fail · … - filled in when the stage ends
    detail: str = ""
    index: int = 0  # 1-based position in this run
    seconds: float = 0.0


class Observer(Protocol):
    """Where the workflow is right now - implemented by the agent, which owns the IDE connection."""

    async def started(self, stage: Stage, ahead: list[Stage]) -> None:
        """``stage`` begins; ``ahead`` are the stages that follow if everything passes."""

    async def finished(self, stage: Stage) -> None:
        """``stage`` ended; ``outcome``, ``detail`` and ``seconds`` are filled in."""


def detect_checks(cwd: Path) -> list[Check]:
    if (cwd / "pyproject.toml").exists() or (cwd / "pytest.ini").exists() or (cwd / "tests").is_dir():
        return [Check("pytest", "pytest -q")]
    if (cwd / "package.json").exists():
        return [Check("npm test", "npm test")]
    if (cwd / "go.mod").exists():
        return [Check("go test", "go test ./...")]
    if (cwd / "gradlew").exists():
        return [Check("gradle test", "./gradlew test")]
    return []


def load_config(cwd: Path) -> WorkflowConfig:
    path = cwd / ".myagent" / "workflow.json"
    cfg = WorkflowConfig()
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        cfg.implementer = raw.get("implementer", cfg.implementer)
        cfg.repairer = raw.get("repairer", cfg.repairer)
        cfg.reviewer = raw.get("reviewer", cfg.reviewer)
        cfg.max_repairs = max(0, min(10, int(raw.get("maxRepairs", cfg.max_repairs))))
        cfg.checks = [Check(c["name"], c["command"], int(c.get("timeout", 300))) for c in raw.get("checks", [])]
    if not cfg.checks:
        cfg.checks = detect_checks(cwd)
    return cfg


IMPLEMENT = """You are the implementer in a multi-agent workflow. Work in this workspace and do not ask questions.

Task: {task}

Definition of done: these checks must pass afterwards: {checks}.
Make the change, run what you can, and finish with a short summary of what you changed."""

REPAIR = """You are the repairer in a multi-agent workflow. Another agent implemented this task:

Task: {task}

Its summary: {summary}

These checks failed:
{failures}

Fix the code so the checks pass. Do not delete or weaken tests. Finish with a short summary of what you changed."""

REVIEW = """You are the reviewer in a multi-agent workflow. Task: {task}

Review the current changes in this workspace (use `git diff` if available, otherwise read the changed files).
Look for bugs, missing tests and anything that contradicts the task. Do not change files.
Answer with one line `VERDICT: PASS` or `VERDICT: FAIL`, then your findings."""


async def run_workflow(
    task: str,
    cwd: Path,
    cfg: WorkflowConfig,
    delegate: Callable[[str, str], Awaitable[DelegateResult]],
    run_check: Callable[[Check], Awaitable[CheckResult]],
    observer: Observer | None = None,
) -> str:
    """Returns a Markdown report. ``delegate(agent_id, prompt)``, ``run_check`` and ``observer`` are supplied by the agent."""
    stages: list[Stage] = []
    started_at: dict[int, float] = {}

    async def begin(kind: str, who: str, ahead: list[Stage]) -> Stage:
        stage = Stage(kind, who, index=len(stages) + 1)
        stages.append(stage)
        started_at[stage.index] = time.monotonic()
        if observer:
            await observer.started(stage, ahead)
        return stage

    async def end(stage: Stage, outcome: str, detail: str) -> None:
        stage.outcome, stage.detail = outcome, detail[-800:]
        stage.seconds = time.monotonic() - started_at[stage.index]
        if observer:
            await observer.finished(stage)

    def then_verify(from_check: int = 0) -> list[Stage]:
        """What follows a stage if all goes well: the (remaining) checks, then the review."""
        return [Stage("check", c.name) for c in cfg.checks[from_check:]] + ([Stage("review", cfg.reviewer)] if cfg.reviewer else [])

    if not cfg.checks:
        return _report("Configure checks first: no test command found. Add `.myagent/workflow.json` with a `checks` list.", stages)
    checks_text = ", ".join(f"`{c.command}`" for c in cfg.checks)

    stage = await begin("implement", cfg.implementer, then_verify())
    result = await delegate(cfg.implementer, IMPLEMENT.format(task=task, checks=checks_text))
    await end(stage, result.stop_reason, result.text)
    if not result.ok:
        return _report(f"Implementation did not complete ({result.stop_reason}).", stages)
    summary = result.text

    for attempt in range(cfg.max_repairs + 1):
        failures: list[tuple[str, str]] = []
        for i, check in enumerate(cfg.checks):
            stage = await begin("check", check.name, then_verify(i + 1))
            outcome = await run_check(check)
            await end(stage, outcome.status, outcome.output)
            if outcome.status == "blocked":
                return _report(f"Not verified: the check `{check.command}` was not allowed to run.", stages)
            if outcome.status == "fail":
                failures.append((check.command, outcome.output[-3000:]))

        if not failures and cfg.reviewer:
            stage = await begin("review", cfg.reviewer, [])
            review = await delegate(cfg.reviewer, REVIEW.format(task=task))
            verdict = "pass" if "VERDICT: PASS" in review.text.upper() else ("fail" if review.ok else review.stop_reason)
            await end(stage, verdict, review.text)
            if verdict != "pass":
                failures.append(("review", review.text[-3000:] or verdict))

        if not failures:
            return _report("Configured checks passed" + (" and the review found no blockers." if cfg.reviewer else "."), stages)
        if attempt == cfg.max_repairs:
            break

        failures_text = "\n\n".join(f"### {cmd}\n```\n{out}\n```" for cmd, out in failures)
        stage = await begin("repair", cfg.repairer, then_verify())
        repair = await delegate(cfg.repairer, REPAIR.format(task=task, summary=summary, failures=failures_text))
        await end(stage, repair.stop_reason, repair.text)
        if not repair.ok:
            return _report(f"Repair did not complete ({repair.stop_reason}).", stages)
        summary = repair.text

    return _report(f"Not verified after {cfg.max_repairs} repair{'s' if cfg.max_repairs != 1 else ''}.", stages)


def fmt_duration(seconds: float) -> str:
    return f"{seconds:.1f}s" if seconds < 60 else f"{int(seconds // 60)}m {int(seconds % 60):02d}s"


def _report(headline: str, stages: list[Stage]) -> str:
    lines = [f"### Workflow: {headline}", "", "| # | stage | who | result | time |", "|---|---|---|---|---|"]
    for s in stages:
        lines.append(f"| {s.index} | {s.kind} | {s.who} | {s.outcome} | {fmt_duration(s.seconds)} |")
    evidence = [s for s in stages if s.kind == "check" and s.detail]
    if evidence:
        last = evidence[-1]
        lines += ["", f"Last check output (`{last.who}`):", "```", last.detail.strip()[-1200:], "```"]
    lines += ["", "_Checks are evidence; agent summaries are not._"]
    return "\n".join(lines)

"""Claude-format skills: discovery, catalog and on-demand loading.

A skill is a directory with a ``SKILL.md`` whose YAML frontmatter has at least
``name`` and ``description``; the body is the procedure the model follows.
Reference files and scripts live next to it and are read on demand.

Discovery looks in these places, lowest to highest precedence:

1. extra roots: ``MYAGENT_SKILL_DIRS`` entries, the session's additional
   directories and the client's ``_meta.additionalRoots`` - this is how
   IntelliJ IDEA shares its bundled skills (ij-debugger and friends)
2. user skills: ``~/.claude/skills``, ``~/.agents/skills``
3. project skills: ``<cwd>/.claude/skills``, ``<cwd>/.agents/skills``

A project skill overrides a user skill with the same name, which overrides an
extra one. Inside one root the first match wins.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# A root may be a skills directory itself or a parent that holds one of these.
SKILL_SUBDIRS = (".claude/skills", ".agents/skills", "skills")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path  # the SKILL.md
    source: str  # "extra", "user" or "project" - where it was found

    @property
    def directory(self) -> Path:
        return self.path.parent


def skill_roots(cwd: Path, extra_roots: list[str] | None = None) -> list[tuple[str, Path]]:
    """Ordered (source, directory) pairs, lowest precedence first."""
    roots: list[tuple[str, Path]] = []
    for raw in [*(os.environ.get("MYAGENT_SKILL_DIRS", "").split(os.pathsep)), *(extra_roots or [])]:
        if raw:
            roots.extend(("extra", d) for d in _expand(Path(raw).expanduser()))
    home = Path.home()
    roots.extend(("user", home / sub) for sub in (".claude/skills", ".agents/skills"))
    roots.extend(("project", cwd / sub) for sub in (".claude/skills", ".agents/skills"))
    return [(source, d) for source, d in roots if d.is_dir()]


def _expand(root: Path) -> list[Path]:
    """A root that is a skills directory itself, or contains well-known ones."""
    found = [root / sub for sub in SKILL_SUBDIRS if (root / sub).is_dir()]
    return found or [root]


def discover(cwd: Path, extra_roots: list[str] | None = None) -> list[Skill]:
    """All skills visible to a session, higher-precedence sources overriding lower ones."""
    by_name: dict[str, Skill] = {}
    for source, directory in skill_roots(cwd, extra_roots):
        for skill in _scan(directory, source):
            by_name[skill.name] = skill  # later roots have higher precedence
    skills = sorted(by_name.values(), key=lambda s: s.name)
    log.info("skills: %s", ", ".join(f"{s.name} ({s.source})" for s in skills) or "none")
    return skills


def _scan(directory: Path, source: str) -> list[Skill]:
    skills: list[Skill] = []
    seen: set[str] = set()
    for child in sorted(directory.iterdir()):
        manifest = child / "SKILL.md"
        if not manifest.is_file():
            continue
        meta = parse_frontmatter(manifest.read_text(encoding="utf-8", errors="replace"))
        name = (meta.get("name") or child.name).strip()
        description = " ".join(meta.get("description", "").split())
        if not description:
            log.warning("skill %s has no description, skipped", manifest)
            continue
        if name in seen:
            continue  # first match within one root wins
        seen.add(name)
        skills.append(Skill(name=name, description=description, path=manifest, source=source))
    return skills


def parse_frontmatter(text: str) -> dict[str, str]:
    """The ``---`` block at the top of SKILL.md: simple ``key: value`` pairs,
    with indented continuation lines folded into the previous value."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    key = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line[:1].isspace() and key:
            meta[key] += " " + line.strip()
        elif ":" in line and not line.startswith("#"):
            key, _, value = line.partition(":")
            key = key.strip()
            meta[key] = value.strip().strip('"').strip("'")
    return meta


def body(skill: Skill) -> str:
    """The instructions without the frontmatter, plus where relative paths resolve."""
    text = skill.path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4 :]
    return f"Base directory for this skill: {skill.directory}\n\n{text.strip()}\n"


def catalog(skills: list[Skill]) -> str:
    """The short list the model sees in its system prompt."""
    if not skills:
        return ""
    lines = [f"- {s.name}: {s.description} (file: {s.path})" for s in skills]
    return (
        "Skills available to you - reusable procedures. When a task matches a description, call "
        "load_skill with its name and follow the instructions; read its reference files with read_file.\n"
        + "\n".join(lines)
    )

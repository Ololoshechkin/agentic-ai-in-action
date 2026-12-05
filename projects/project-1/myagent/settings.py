"""Per-workspace model settings that the user, or the agent itself, can edit.

The file is ``.myagent/settings`` in the session's working directory::

    # Which model answers. Re-read before every prompt turn.
    provider = openai
    model = gpt-5

Both keys are optional. Missing ones fall back to the environment
(``MYAGENT_PROVIDER``, ``MYAGENT_MODEL``, the API keys). The file lives inside
the workspace, so asking the agent "switch to OpenAI" is just a ``write_file``,
with the usual diff and permission prompt in the IDE.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

SETTINGS_FILE = ".myagent/settings"
KEYS = {"provider", "model"}

_LINE = re.compile(r"^\s*([A-Za-z_][\w.-]*)\s*[=:]\s*(.*?)\s*$")


def load_settings(root: Path) -> dict[str, str]:
    """Read ``key = value`` lines; ``#`` starts a comment. Unknown keys are ignored."""
    path = root / SETTINGS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as e:
        log.warning("cannot read %s: %s", path, e)
        return {}

    settings: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0]
        if not line.strip():
            continue
        match = _LINE.match(line)
        if not match:
            log.warning("ignoring malformed line in %s: %r", path, raw)
            continue
        key, value = match.group(1).lower(), match.group(2).strip("\"'")
        if key in KEYS and value:
            settings[key] = value.lower() if key == "provider" else value
    return settings

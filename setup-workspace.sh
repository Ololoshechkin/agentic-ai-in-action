#!/usr/bin/env bash
# Prepare a throw-away copy of project-3 for the multi-agent workflow demo.
#
#   demo/setup-workspace.sh [target]      default target: ~/tmp/acp-gitex-project-3
#
# The copy gets its own virtualenv (uv sync - a copied .venv would still import the
# original package), a git baseline commit (so the reviewer can `git diff` and you can
# see exactly what the agents changed), a .gitignore and .myagent/workflow.json with
# the three roles: Codex implements, Claude Code repairs, My Agent (project-2) reviews.
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-$HOME/tmp/acp-gitex-project-3}"
if [ -e "$TARGET" ]; then
  echo "Refusing to touch the existing $TARGET - remove it or pass another path." >&2
  exit 1
fi
mkdir -p "$TARGET"
rsync -a --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude '*.pyc' --exclude .myagent --exclude demo "$SRC/" "$TARGET/"
cd "$TARGET"
cat > .gitignore <<'GI'
.venv/
__pycache__/
.pytest_cache/
*.pyc
.myagent/sessions/
.myagent/*.log
GI
mkdir -p .myagent
cat > .myagent/workflow.json <<'WF'
{
  "implementer": "codex",
  "repairer": "claude",
  "reviewer": "self",
  "checks": [{"name": "pytest", "command": "uv run pytest -q", "timeout": 600}],
  "maxRepairs": 2
}
WF
echo "Installing the copy's own environment (uv sync)…"
uv sync --quiet
git init -q
git add -A
git -c user.name="workflow demo" -c user.email="demo@example.invalid" commit -q -m "baseline: project-3 before the workflow"
echo "Baseline tests:"
uv run --quiet pytest -q 2>&1 | tail -1
echo
echo "Workspace ready: $TARGET"
echo "  IDE:      open it, pick 'Gitex MultiAgent' in the chat, paste demo/task.txt"
echo "  terminal: $SRC/.venv/bin/python $SRC/demo/drive.py --cwd \"$TARGET\" \"@$SRC/demo/task.txt\""

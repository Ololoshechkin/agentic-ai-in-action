#!/usr/bin/env bash
# Launch script for ACP clients (IntelliJ IDEA, Zed, ...).
# stdout is the protocol channel; everything else goes to stderr.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -x "$DIR/.venv/bin/python" ]; then
  exec "$DIR/.venv/bin/python" -m myagent "$@"
fi
exec uv run --quiet --project "$DIR" python -m myagent "$@"

"""Entry point: ``python -m myagent`` (or the ``myagent`` console script).

An ACP agent is a process that reads JSON-RPC from stdin and writes JSON-RPC
to stdout. Everything else - logs included - must go to stderr, or the client
will choke on the first stray line.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys

from acp import run_agent

from .agent import MyAgent


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("MYAGENT_LOG", "INFO"),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run_agent(MyAgent()))


if __name__ == "__main__":
    main()

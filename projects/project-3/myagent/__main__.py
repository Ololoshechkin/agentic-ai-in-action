"""Entry point: ``python -m myagent`` (or the ``myagent`` console script).

An ACP agent is a process that reads JSON-RPC from stdin and writes JSON-RPC
to stdout. Everything else - logs included - must go to stderr, or the client
will choke on the first stray line. IntelliJ IDEA copies that stderr into its
own ``idea.log``; set ``MYAGENT_LOG_FILE`` to also get it in a file of your own.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys

from acp import run_agent

from .agent import MyAgent


def main() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if os.environ.get("MYAGENT_LOG_FILE"):
        handlers.append(logging.FileHandler(os.environ["MYAGENT_LOG_FILE"], encoding="utf-8"))
    logging.basicConfig(
        level=os.environ.get("MYAGENT_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    asyncio.run(run_agent(MyAgent()))


if __name__ == "__main__":
    main()

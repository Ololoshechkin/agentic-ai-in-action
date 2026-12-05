"""My Agent: a small coding agent that speaks the Agent Client Protocol.

Step 3 of the workshop. On top of steps 1 and 2 (ACP agent, IDE tools,
skills) the agent is now also an ACP *client*:

- ``orchestra.py``  spawns other agents (Claude Code, Codex, Gemini CLI, a
                    second copy of itself) over ACP and bridges them to the IDE
- ``workflow.py``   implement -> verify -> repair, deterministically
- ``agent.py``      ``/agents``, ``/delegate``, ``/workflow`` and a ``delegate``
                    tool for the model; children shown as subagent sessions
"""

__version__ = "0.3.0"
AGENT_NAME = "my-agent"
AGENT_TITLE = "My Agent (Python)"

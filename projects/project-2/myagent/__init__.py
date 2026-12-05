"""My Agent: a small coding agent that speaks the Agent Client Protocol.

Step 1 of the workshop. The package is deliberately tiny:

- ``agent.py``   the ACP side: initialize, sessions, prompt turns, tool-call
                 updates, permission requests, cancellation
- ``llm.py``     the model side: one interface, several providers
- ``tools.py``   the hands: read, write, list, search, run
- ``prompts.py`` the system prompt
"""

__version__ = "0.1.0"
AGENT_NAME = "my-agent"
AGENT_TITLE = "My Agent (Python)"

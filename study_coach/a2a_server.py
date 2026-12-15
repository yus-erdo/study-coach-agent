"""Expose Study Coach Agent over the Agent2Agent (A2A) protocol.

Serves an auto-generated `/.well-known/agent-card.json` and A2A JSON-RPC endpoint
so external LMS or orchestrator agents can delegate study-plan generation over A2A.
Run with: `uvicorn study_coach.a2a_server:a2a_app --host 0.0.0.0 --port 8001`
"""

from __future__ import annotations

from study_coach.agent import root_agent
from study_coach.config.settings import get_settings


def create_a2a_app():
    """Wrap `root_agent` with ADK's `to_a2a` utility."""
    from google.adk.a2a.utils.agent_to_a2a import to_a2a

    settings = get_settings()
    return to_a2a(root_agent, host=settings.a2a_host, port=settings.a2a_port)


try:
    a2a_app = create_a2a_app()
except ImportError:
    a2a_app = None

"""ADK McpToolset connector for the local Study Coach Knowledge Base MCP server.

Uses explicit tool allowlisting (`tool_filter`) to prevent dynamic capability injection
('rug pulls') from exposing unexpected MCP tools at runtime.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ALLOWED_MCP_TOOLS = [
    "search_curriculum_knowledge_base",
    "upsert_study_flashcard",
    "list_weak_curriculum_topics",
]


def build_study_kb_mcp_toolset() -> Any:
    """Create an ADK `McpToolset` connected over `stdio` to `mcp_server/study_kb_server.py`."""
    from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
    from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
    from mcp import StdioServerParameters

    server_script = Path(__file__).resolve().parents[2] / "mcp_server" / "study_kb_server.py"
    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=StdioServerParameters(
                command=sys.executable,
                args=[str(server_script)],
            )
        ),
        tool_filter=ALLOWED_MCP_TOOLS,
    )

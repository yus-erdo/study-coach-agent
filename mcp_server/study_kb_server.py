"""Standalone MCP (Model Context Protocol) stdio server for the Study Coach Knowledge Base.

Exposes a persistent SQLite curriculum & flashcard database over MCP with:
- Descriptive tool names (search_curriculum_knowledge_base, upsert_study_flashcard, list_weak_curriculum_topics)
- Explicit JSON Schemas for all tool arguments
- Guided, structured JSON error responses for LLM self-recovery
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from study_coach.memory.db_init import DEFAULT_DB_PATH, init_knowledge_db

server: Any = Server("study-coach-knowledge-base")


@server.list_tools()
async def list_tools() -> list[Tool]:
    """Expose strictly typed MCP tools with explicit JSON Schemas."""
    return [
        Tool.model_validate(
            {
                "name": "search_curriculum_knowledge_base",
                "description": (
                    "Search the persistent curriculum knowledge base for verified study notes and common "
                    "misconceptions matching a keyword or topic ID. Use before authoring explanations or quizzes."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "minLength": 2,
                            "description": "Topic ID, title, or keyword (e.g., 'binary search', 'cs-dp', 'CAP').",
                        },
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 10,
                            "default": 5,
                            "description": "Maximum number of curriculum entries to return.",
                        },
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            }
        ),
        Tool.model_validate(
            {
                "name": "upsert_study_flashcard",
                "description": (
                    "Create or update a persistent spaced-repetition flashcard linked to an existing curriculum topic_id. "
                    "Idempotent on (topic_id, front_question)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "topic_id": {
                            "type": "string",
                            "description": "Valid curriculum topic_id (e.g., 'cs-bst', 'cs-dp').",
                        },
                        "front_question": {
                            "type": "string",
                            "minLength": 5,
                            "description": "Clear question prompt for the front of the flashcard.",
                        },
                        "back_answer": {
                            "type": "string",
                            "minLength": 3,
                            "description": "Concise, accurate answer for the back of the flashcard.",
                        },
                        "difficulty": {
                            "type": "string",
                            "enum": ["easy", "medium", "hard"],
                            "default": "medium",
                            "description": "Calibrated difficulty tier.",
                        },
                    },
                    "required": ["topic_id", "front_question", "back_answer"],
                    "additionalProperties": False,
                },
            }
        ),
        Tool.model_validate(
            {
                "name": "list_weak_curriculum_topics",
                "description": (
                    "List curriculum topics ordered by lowest learner mastery score so the Study Coach can "
                    "prioritize weak areas during adaptive study planning."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "learner_id": {
                            "type": "string",
                            "minLength": 2,
                            "description": "Anonymized learner identifier (never an email or raw PII).",
                        },
                        "max_mastery_threshold": {
                            "type": "number",
                            "minimum": 0.0,
                            "maximum": 1.0,
                            "default": 0.75,
                            "description": "Return topics with mastery_score at or below this threshold.",
                        },
                    },
                    "required": ["learner_id"],
                    "additionalProperties": False,
                },
            }
        ),
    ]


def handle_mcp_tool_call(
    name: str, arguments: dict[str, Any], db_path: str = DEFAULT_DB_PATH
) -> dict[str, Any]:
    """Execute an MCP tool call synchronously against the SQLite DB with guided error recovery."""
    conn = init_knowledge_db(db_path)
    try:
        if name == "search_curriculum_knowledge_base":
            query = str(arguments.get("query", "")).strip()
            if len(query) < 2:
                return {
                    "status": "error",
                    "error_code": "INVALID_QUERY",
                    "message": "Query must be at least 2 characters.",
                    "recovery_instructions": "Retry with a specific subject keyword such as 'binary search', 'CAP', or 'bias'.",
                }
            limit = int(arguments.get("limit", 5))
            pattern = f"%{query}%"
            rows = conn.execute(
                """
                SELECT topic_id, title, subject, summary, common_misconception
                FROM curriculum_topics
                WHERE topic_id LIKE ? OR title LIKE ? OR subject LIKE ? OR summary LIKE ?
                LIMIT ?
                """,
                (pattern, pattern, pattern, pattern, limit),
            ).fetchall()
            if not rows:
                available = [
                    r["topic_id"]
                    for r in conn.execute("SELECT topic_id FROM curriculum_topics").fetchall()
                ]
                return {
                    "status": "error",
                    "error_code": "TOPIC_NOT_FOUND",
                    "message": f"No curriculum notes matched '{query}'.",
                    "recovery_instructions": f"Retry with one of the available topic_ids: {available}.",
                }
            return {"status": "ok", "results": [dict(r) for r in rows]}

        if name == "upsert_study_flashcard":
            topic_id = str(arguments.get("topic_id", "")).strip()
            front = str(arguments.get("front_question", "")).strip()
            back = str(arguments.get("back_answer", "")).strip()
            difficulty = str(arguments.get("difficulty", "medium")).strip()

            topic_exists = conn.execute(
                "SELECT 1 FROM curriculum_topics WHERE topic_id = ?", (topic_id,)
            ).fetchone()
            if not topic_exists:
                available = [
                    r["topic_id"]
                    for r in conn.execute("SELECT topic_id FROM curriculum_topics").fetchall()
                ]
                return {
                    "status": "error",
                    "error_code": "UNKNOWN_TOPIC_ID",
                    "message": f"Topic '{topic_id}' does not exist in curriculum_topics.",
                    "recovery_instructions": f"Call search_curriculum_knowledge_base first or use a valid topic_id from {available}.",
                }
            if difficulty not in {"easy", "medium", "hard"}:
                return {
                    "status": "error",
                    "error_code": "INVALID_DIFFICULTY",
                    "message": f"Difficulty '{difficulty}' is invalid.",
                    "recovery_instructions": "Retry with difficulty set to 'easy', 'medium', or 'hard'.",
                }

            conn.execute(
                """
                INSERT INTO study_flashcards (topic_id, front_question, back_answer, difficulty)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(topic_id, front_question)
                DO UPDATE SET back_answer = excluded.back_answer, difficulty = excluded.difficulty
                """,
                (topic_id, front, back, difficulty),
            )
            conn.commit()
            return {
                "status": "ok",
                "topic_id": topic_id,
                "front_question": front,
                "difficulty": difficulty,
            }

        if name == "list_weak_curriculum_topics":
            learner_id = str(arguments.get("learner_id", "")).strip()
            threshold = float(arguments.get("max_mastery_threshold", 0.75))
            if not learner_id:
                return {
                    "status": "error",
                    "error_code": "MISSING_LEARNER_ID",
                    "message": "learner_id is required.",
                    "recovery_instructions": "Pass an anonymized learner_id such as 'learner_001'.",
                }
            rows = conn.execute(
                """
                SELECT
                    t.topic_id,
                    t.title,
                    t.subject,
                    COALESCE(m.mastery_score, 0.0) AS mastery_score,
                    COALESCE(m.repetitions, 0) AS repetitions,
                    m.next_review_iso
                FROM curriculum_topics t
                LEFT JOIN learner_mastery m
                    ON t.topic_id = m.topic_id AND m.learner_id = ?
                WHERE COALESCE(m.mastery_score, 0.0) <= ?
                ORDER BY mastery_score ASC, t.topic_id ASC
                """,
                (learner_id, threshold),
            ).fetchall()
            return {"status": "ok", "learner_id": learner_id, "weak_topics": [dict(r) for r in rows]}

        return {
            "status": "error",
            "error_code": "UNKNOWN_TOOL",
            "message": f"Tool '{name}' is not registered on study-coach-knowledge-base.",
            "recovery_instructions": "Call list_tools to inspect available MCP tools.",
        }
    finally:
        conn.close()


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    """MCP tool execution handler returning serialized JSON."""
    payload = handle_mcp_tool_call(name, arguments or {})
    return [TextContent(type="text", text=json.dumps(payload))]


async def main() -> None:
    """Run the Study Coach Knowledge Base MCP server over stdio."""
    init_knowledge_db()
    async with stdio_server() as (read_stream, write_stream):
        init_options = server.create_initialization_options()
        await server.run(read_stream, write_stream, init_options)


if __name__ == "__main__":
    asyncio.run(main())

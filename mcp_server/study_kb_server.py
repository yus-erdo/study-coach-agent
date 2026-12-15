"""Standalone MCP (Model Context Protocol) stdio server for the Study Coach Knowledge Base.

Exposes a persistent SQLite curriculum & flashcard database over MCP using `FastMCP` with:
- Descriptive tool names (search_curriculum_knowledge_base, upsert_study_flashcard, list_weak_curriculum_topics)
- Strict type annotations automatically compiled into explicit JSON Schemas
- Guided, structured JSON error responses for LLM self-recovery
"""

from __future__ import annotations

import json
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from study_coach.memory.db_init import DEFAULT_DB_PATH, init_knowledge_db

mcp_server = FastMCP("study-coach-knowledge-base")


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


@mcp_server.tool()
def search_curriculum_knowledge_base(query: str, limit: int = 5) -> str:
    """Search the persistent curriculum knowledge base for verified study notes and misconceptions.

    Args:
        query: Topic ID, title, or keyword (minimum 2 characters, e.g., 'binary search', 'CAP').
        limit: Maximum number of curriculum entries to return (1–10).

    Returns:
        Serialized JSON with matching curriculum records or guided recovery instructions.
    """
    return json.dumps(handle_mcp_tool_call("search_curriculum_knowledge_base", {"query": query, "limit": limit}))


@mcp_server.tool()
def upsert_study_flashcard(
    topic_id: str,
    front_question: str,
    back_answer: str,
    difficulty: Literal["easy", "medium", "hard"] = "medium",
) -> str:
    """Create or update a persistent spaced-repetition flashcard linked to an existing topic_id.

    Args:
        topic_id: Valid curriculum topic_id (e.g., 'cs-bst', 'cs-dp', 'sys-cap').
        front_question: Clear question prompt for the front of the flashcard.
        back_answer: Concise, accurate answer for the back of the flashcard.
        difficulty: Calibrated difficulty tier ('easy', 'medium', or 'hard').

    Returns:
        Serialized JSON confirmation or guided error response.
    """
    return json.dumps(
        handle_mcp_tool_call(
            "upsert_study_flashcard",
            {
                "topic_id": topic_id,
                "front_question": front_question,
                "back_answer": back_answer,
                "difficulty": difficulty,
            },
        )
    )


@mcp_server.tool()
def list_weak_curriculum_topics(learner_id: str, max_mastery_threshold: float = 0.75) -> str:
    """List curriculum topics ordered by lowest learner mastery score for adaptive study planning.

    Args:
        learner_id: Anonymized learner identifier (never an email or raw PII).
        max_mastery_threshold: Return topics with mastery_score at or below this threshold (0.0–1.0).

    Returns:
        Serialized JSON list of weak curriculum topics.
    """
    return json.dumps(
        handle_mcp_tool_call(
            "list_weak_curriculum_topics",
            {"learner_id": learner_id, "max_mastery_threshold": max_mastery_threshold},
        )
    )


if __name__ == "__main__":
    init_knowledge_db()
    mcp_server.run(transport="stdio")

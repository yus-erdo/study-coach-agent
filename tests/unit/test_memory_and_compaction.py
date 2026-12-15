"""Unit tests for Persistent Session State, Async Memory Operations, and History Compaction."""

from __future__ import annotations

import asyncio
from pathlib import Path

from study_coach.memory.async_memory import AsyncMemoryConsolidator
from study_coach.memory.compaction import ConversationTurn, SlidingWindowHistoryCompactor
from study_coach.memory.session_store import PersistentStudyRepository


def test_persistent_study_repository_survives_reopen(tmp_path: Path) -> None:
    db_path = str(tmp_path / "persist.db")
    repo1 = PersistentStudyRepository(db_path=db_path)
    repo1.update_sm2_schedule("learner_007", "ml-bias-variance", recall_quality=4)

    # Re-instantiate repository on same SQLite file to verify persistence across restarts
    repo2 = PersistentStudyRepository(db_path=db_path)
    rows = repo2.get_learner_mastery("learner_007", topic_id="ml-bias-variance")
    assert len(rows) == 1
    assert rows[0]["repetitions"] == 1
    assert rows[0]["mastery_score"] > 0.0


def test_history_compactor_reduces_token_bloat_and_scrubs_pii() -> None:
    compactor = SlidingWindowHistoryCompactor(max_tokens=50, keep_recent_turns=2)
    turns = [
        ConversationTurn(role="user", content="My email is bob@example.com and I want to study BSTs " * 6),
        ConversationTurn(role="model", content="Let us review Binary Search Tree invariants in detail. " * 6),
        ConversationTurn(role="user", content="Can you quiz me on worst-case time complexity?"),
        ConversationTurn(role="model", content="Sure! What is the worst-case search complexity in an unbalanced BST?"),
    ]
    compacted = compactor.compact(turns)
    assert len(compacted) == 3  # 1 summary turn + 2 recent verbatim turns
    assert compacted[0].role == "system"
    assert "COMPACTED_HISTORY_SUMMARY" in compacted[0].content
    assert "bob@example.com" not in compacted[0].content
    assert "[REDACTED_EMAIL]" in compacted[0].content
    assert compacted[-1].content == turns[-1].content


def test_async_memory_consolidation_is_non_blocking_and_redacts_pii() -> None:
    async def _run() -> None:
        consolidator = AsyncMemoryConsolidator()
        task = consolidator.schedule_consolidation(
            learner_id="learner_009",
            session_id="sess-async-1",
            raw_session_summary="Learner alice@example.com struggled with CAP theorem partition tolerance.",
        )
        # Task is scheduled asynchronously and not yet completed synchronously
        assert isinstance(task, asyncio.Task)
        await consolidator.flush()

        entries = consolidator.stored_entries
        assert len(entries) == 1
        assert "alice@example.com" not in entries[0].fact
        assert "[REDACTED_EMAIL]" in entries[0].fact
        assert "CAP theorem" in entries[0].fact

    asyncio.run(_run())

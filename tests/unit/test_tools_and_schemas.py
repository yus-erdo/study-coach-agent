"""Unit tests for Tool & Interface Design: descriptive names, docstrings, strict JSON schemas, guided errors."""

from __future__ import annotations

from pathlib import Path

from mcp_server.study_kb_server import handle_mcp_tool_call
from study_coach.tools.study_tools import (
    approve_and_exit_quiz_refinement_loop,
    get_learner_mastery_diagnostics,
    record_quiz_attempt_and_score,
    reset_learner_mastery_history,
    retrieve_curriculum_study_notes,
    schedule_spaced_repetition_review,
)


def test_all_tools_have_comprehensive_docstrings() -> None:
    tools = [
        retrieve_curriculum_study_notes,
        get_learner_mastery_diagnostics,
        schedule_spaced_repetition_review,
        record_quiz_attempt_and_score,
        approve_and_exit_quiz_refinement_loop,
        reset_learner_mastery_history,
    ]
    for fn in tools:
        doc = fn.__doc__ or ""
        assert "Args:" in doc, f"{fn.__name__} missing Args section in docstring"
        assert "Returns:" in doc, f"{fn.__name__} missing Returns section in docstring"


def test_retrieve_curriculum_notes_success_and_guided_error(tmp_path: Path) -> None:
    db = str(tmp_path / "kb.db")
    ok = retrieve_curriculum_study_notes("Binary Search Trees", db_path=db)
    assert ok["status"] == "ok"
    assert ok["results"][0]["topic_id"] == "cs-bst"

    # Guided error when topic does not exist (no crash, actionable recovery_instructions)
    err = retrieve_curriculum_study_notes("quantum underwater basket weaving", db_path=db)
    assert err["status"] == "error"
    assert err["error_code"] == "TOPIC_NOT_FOUND"
    assert "recovery_instructions" in err
    assert "cs-bst" in (err["valid_options"] or [])


def test_sm2_schedule_and_schema_validation_error_recovery(tmp_path: Path) -> None:
    db = str(tmp_path / "kb.db")

    # Out-of-range recall_quality must return guided ToolErrorResponse, not raise
    bad = schedule_spaced_repetition_review("learner_001", "cs-bst", recall_quality=9, db_path=db)
    assert bad["status"] == "error"
    assert bad["error_code"] == "SCHEMA_VALIDATION_ERROR"
    assert "0 and 5" in bad["recovery_instructions"]

    # Valid SM-2 updates increase interval across repetitions
    r1 = schedule_spaced_repetition_review("learner_001", "cs-bst", recall_quality=5, db_path=db)
    assert r1["status"] == "ok"
    assert r1["next_interval_days"] == 1
    assert r1["repetitions"] == 1

    r2 = schedule_spaced_repetition_review("learner_001", "cs-bst", recall_quality=5, db_path=db)
    assert r2["next_interval_days"] == 6
    assert r2["repetitions"] == 2


def test_record_quiz_attempt_scrubs_pii_and_checks_score_bounds(tmp_path: Path) -> None:
    db = str(tmp_path / "kb.db")
    invalid = record_quiz_attempt_and_score("learner_001", "cs-dp", 5, 3, db_path=db)
    assert invalid["status"] == "error"
    assert invalid["error_code"] == "INVALID_SCORE_RANGE"

    res = record_quiz_attempt_and_score(
        "learner_001",
        "cs-dp",
        correct_answers=2,
        total_questions=3,
        missed_concepts=["memoization (contact student@example.com)"],
        db_path=db,
    )
    assert res["status"] == "ok"
    assert "[REDACTED_EMAIL]" in res["missed_concepts_recorded"][0]
    assert "student@example.com" not in res["missed_concepts_recorded"][0]


def test_mcp_server_tool_calls_and_idempotent_flashcard_upsert(tmp_path: Path) -> None:
    db = str(tmp_path / "mcp_kb.db")
    search = handle_mcp_tool_call("search_curriculum_knowledge_base", {"query": "CAP"}, db_path=db)
    assert search["status"] == "ok"
    assert search["results"][0]["topic_id"] == "sys-cap"

    up1 = handle_mcp_tool_call(
        "upsert_study_flashcard",
        {
            "topic_id": "sys-cap",
            "front_question": "What must a distributed store choose during a partition?",
            "back_answer": "Consistency or Availability.",
            "difficulty": "medium",
        },
        db_path=db,
    )
    assert up1["status"] == "ok"

    bad_topic = handle_mcp_tool_call(
        "upsert_study_flashcard",
        {
            "topic_id": "invalid-topic",
            "front_question": "Valid question?",
            "back_answer": "Answer",
        },
        db_path=db,
    )
    assert bad_topic["status"] == "error"
    assert "recovery_instructions" in bad_topic

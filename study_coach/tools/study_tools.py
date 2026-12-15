"""Strictly Typed, Self-Recovering ADK Study Coach Tools.

Every tool adheres to the AgentOps Tool & Interface Design standards:
1. Descriptive, domain-specific verb-noun names (no generic `update_db`).
2. Comprehensive Google-style docstrings describing purpose, parameters, and return structure.
3. Explicit Pydantic v2 input and output JSON schemas (`extra="forbid"`).
4. Guided error handling returning actionable `recovery_instructions` instead of raising crashes.
5. OpenTelemetry span instrumentation (`agent.tool.*`).
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import ValidationError

from study_coach.memory.session_store import PersistentStudyRepository
from study_coach.observability.tracing import trace_agent_span
from study_coach.schemas.models import (
    LearnerDiagnosticsInput,
    LearnerDiagnosticsOutput,
    RecordQuizAttemptInput,
    RecordQuizAttemptOutput,
    ResetMasteryHistoryInput,
    RetrieveStudyNotesInput,
    RetrieveStudyNotesOutput,
    ScheduleReviewInput,
    ScheduleReviewOutput,
    StudyNoteRecord,
    ToolErrorResponse,
    TopicMasterySnapshot,
    format_pydantic_error,
)
from study_coach.security.pii_redactor import PIIScrubber


def _get_repo(db_path: str | None = None) -> PersistentStudyRepository:
    return PersistentStudyRepository(db_path=db_path)


def _difficulty_for_mastery(score: float) -> Literal["easy", "medium", "hard"]:
    if score < 0.45:
        return "easy"
    if score < 0.78:
        return "medium"
    return "hard"


def retrieve_curriculum_study_notes(
    topic_query: str,
    max_results: int = 3,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Retrieve verified curriculum study notes and common misconceptions from the knowledge base.

    Use this tool BEFORE explaining a topic or drafting practice questions so all explanations
    and answer keys remain grounded in verified curriculum content.

    Args:
        topic_query: A curriculum topic_id (e.g., 'cs-bst', 'cs-dp', 'ml-bias-variance', 'sys-cap')
            or subject keyword (minimum 2 characters, maximum 120 characters).
        max_results: Maximum number of matching study note records to return (integer between 1 and 10).
        db_path: Optional SQLite path override (used in automated tests; omit in normal agent calls).

    Returns:
        A JSON-serializable dict matching `RetrieveStudyNotesOutput` on success, or
        `ToolErrorResponse` with `valid_options` and `recovery_instructions` if no match is found.
    """
    with trace_agent_span(
        "agent.tool.retrieve_curriculum_study_notes",
        attributes={"tool.name": "retrieve_curriculum_study_notes", "tool.query": topic_query},
    ):
        try:
            validated = RetrieveStudyNotesInput(topic_query=topic_query, max_results=max_results)
        except ValidationError as exc:
            return format_pydantic_error(
                exc,
                recovery_hint=(
                    "Pass a non-empty topic_query (2–120 chars, e.g. 'Binary Search Trees') "
                    "and max_results between 1 and 10."
                ),
            )

        repo = _get_repo(db_path)
        matches = repo.search_study_notes(validated.topic_query, max_results=validated.max_results)
        if not matches:
            valid_ids = repo.list_valid_topic_ids()
            return ToolErrorResponse(
                error_code="TOPIC_NOT_FOUND",
                message=f"No curriculum notes matched '{validated.topic_query}'.",
                recovery_instructions=(
                    "Retry `retrieve_curriculum_study_notes` using one of the valid topic_ids "
                    "listed in `valid_options`, or tell the learner which topics are currently supported."
                ),
                valid_options=valid_ids,
            ).model_dump()

        output = RetrieveStudyNotesOutput(
            query=validated.topic_query,
            results=[StudyNoteRecord(**item) for item in matches],
        )
        return output.model_dump()


def get_learner_mastery_diagnostics(
    learner_id: str,
    topic_id: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Inspect a learner's persistent spaced-repetition mastery scores and weak areas.

    Use this tool to calibrate quiz difficulty (`easy`, `medium`, `hard`) and prioritize
    weak or overdue topics for the current study session.

    Args:
        learner_id: Anonymized learner identifier (alphanumeric, `_`, `-` only; never an email or PII).
        topic_id: Optional specific topic_id to inspect. Omit to retrieve diagnostics across all topics.
        db_path: Optional SQLite path override (used in automated tests; omit in normal agent calls).

    Returns:
        A JSON-serializable dict matching `LearnerDiagnosticsOutput` containing `overall_mastery`,
        `weakest_topic_id`, and per-topic snapshots, or a guided `ToolErrorResponse`.
    """
    with trace_agent_span(
        "agent.tool.get_learner_mastery_diagnostics",
        attributes={"tool.name": "get_learner_mastery_diagnostics", "learner.id": learner_id},
    ):
        try:
            validated = LearnerDiagnosticsInput(learner_id=learner_id, topic_id=topic_id)
        except ValidationError as exc:
            return format_pydantic_error(
                exc,
                recovery_hint=(
                    "Provide an anonymized learner_id containing only letters, digits, '_' or '-' "
                    "(e.g., 'learner_001'). Never pass raw email addresses."
                ),
            )

        repo = _get_repo(db_path)
        rows = repo.get_learner_mastery(validated.learner_id, topic_id=validated.topic_id)
        if not rows:
            valid_ids = repo.list_valid_topic_ids()
            return ToolErrorResponse(
                error_code="UNKNOWN_TOPIC_ID",
                message=f"Topic '{validated.topic_id}' was not found in the curriculum catalog.",
                recovery_instructions=(
                    "Retry `get_learner_mastery_diagnostics` with `topic_id=None` or pick a valid "
                    "topic_id from `valid_options`."
                ),
                valid_options=valid_ids,
            ).model_dump()

        snapshots = [
            TopicMasterySnapshot(
                topic_id=str(r["topic_id"]),
                title=str(r["title"]),
                mastery_score=float(r["mastery_score"]),
                easiness_factor=float(r["easiness_factor"]),
                interval_days=int(r["interval_days"]),
                repetitions=int(r["repetitions"]),
                recommended_difficulty=_difficulty_for_mastery(float(r["mastery_score"])),
                next_review_iso=r["next_review_iso"],
            )
            for r in rows
        ]
        overall = round(sum(s.mastery_score for s in snapshots) / len(snapshots), 3)
        weakest = min(snapshots, key=lambda s: s.mastery_score).topic_id
        return LearnerDiagnosticsOutput(
            learner_id=validated.learner_id,
            overall_mastery=overall,
            weakest_topic_id=weakest,
            topics=snapshots,
        ).model_dump()


def schedule_spaced_repetition_review(
    learner_id: str,
    topic_id: str,
    recall_quality: int,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Compute and persist the next SM-2 spaced-repetition review date for a learner and topic.

    Idempotently updates the learner's easiness factor, repetition streak, mastery score,
    and next scheduled review date in the persistent SQLite database.

    Args:
        learner_id: Anonymized learner identifier (e.g., 'learner_001').
        topic_id: Valid curriculum topic_id (e.g., 'cs-bst', 'cs-dp', 'ml-bias-variance', 'sys-cap').
        recall_quality: Integer SM-2 recall score from 0 (complete blackout) to 5 (perfect recall).
        db_path: Optional SQLite path override (used in automated tests; omit in normal agent calls).

    Returns:
        A JSON-serializable dict matching `ScheduleReviewOutput`, or a guided `ToolErrorResponse`.
    """
    with trace_agent_span(
        "agent.tool.schedule_spaced_repetition_review",
        attributes={
            "tool.name": "schedule_spaced_repetition_review",
            "learner.id": learner_id,
            "topic.id": topic_id,
        },
    ):
        try:
            validated = ScheduleReviewInput(
                learner_id=learner_id,
                topic_id=topic_id,
                recall_quality=recall_quality,
            )
        except ValidationError as exc:
            return format_pydantic_error(
                exc,
                recovery_hint=(
                    "Ensure learner_id is anonymized (alphanumeric/'_'/'-') and recall_quality is "
                    "an integer between 0 and 5 (inclusive)."
                ),
            )

        repo = _get_repo(db_path)
        valid_ids = repo.list_valid_topic_ids()
        if validated.topic_id not in valid_ids:
            return ToolErrorResponse(
                error_code="UNKNOWN_TOPIC_ID",
                message=f"Cannot schedule review: topic_id '{validated.topic_id}' does not exist.",
                recovery_instructions=(
                    "Call `retrieve_curriculum_study_notes` first or retry with a valid topic_id "
                    "from `valid_options`."
                ),
                valid_options=valid_ids,
            ).model_dump()

        updated = repo.update_sm2_schedule(
            validated.learner_id,
            validated.topic_id,
            validated.recall_quality,
        )
        return ScheduleReviewOutput(
            learner_id=validated.learner_id,
            topic_id=validated.topic_id,
            **updated,
        ).model_dump()


def record_quiz_attempt_and_score(
    learner_id: str,
    topic_id: str,
    correct_answers: int,
    total_questions: int,
    missed_concepts: list[str] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Record a graded quiz attempt, scrub any PII from missed concepts, and update SM-2 mastery.

    Args:
        learner_id: Anonymized learner identifier (e.g., 'learner_001').
        topic_id: Valid curriculum topic_id tested by the quiz.
        correct_answers: Number of questions answered correctly (0 <= correct_answers <= total_questions).
        total_questions: Total number of questions in the quiz (1–20).
        missed_concepts: Optional list of short concept names the learner struggled with.
        db_path: Optional SQLite path override (used in automated tests; omit in normal agent calls).

    Returns:
        A JSON-serializable dict matching `RecordQuizAttemptOutput`, or a guided `ToolErrorResponse`.
    """
    with trace_agent_span(
        "agent.tool.record_quiz_attempt_and_score",
        attributes={"tool.name": "record_quiz_attempt_and_score", "topic.id": topic_id},
    ):
        try:
            validated = RecordQuizAttemptInput(
                learner_id=learner_id,
                topic_id=topic_id,
                correct_answers=correct_answers,
                total_questions=total_questions,
                missed_concepts=missed_concepts or [],
            )
        except ValidationError as exc:
            return format_pydantic_error(
                exc,
                recovery_hint=(
                    "Verify correct_answers >= 0, total_questions between 1 and 20, and learner_id "
                    "is anonymized."
                ),
            )

        if validated.correct_answers > validated.total_questions:
            return ToolErrorResponse(
                error_code="INVALID_SCORE_RANGE",
                message=(
                    f"correct_answers ({validated.correct_answers}) cannot exceed "
                    f"total_questions ({validated.total_questions})."
                ),
                recovery_instructions="Recount the learner's correct answers so correct_answers <= total_questions, then retry.",
            ).model_dump()

        repo = _get_repo(db_path)
        valid_ids = repo.list_valid_topic_ids()
        if validated.topic_id not in valid_ids:
            return ToolErrorResponse(
                error_code="UNKNOWN_TOPIC_ID",
                message=f"Topic '{validated.topic_id}' is not in the curriculum.",
                recovery_instructions="Retry with a valid topic_id from `valid_options`.",
                valid_options=valid_ids,
            ).model_dump()

        scrubber = PIIScrubber()
        clean_missed = [scrubber.redact_text(c) for c in validated.missed_concepts]
        accuracy = round(validated.correct_answers / validated.total_questions, 3)
        derived_quality = min(5, max(0, round(accuracy * 5)))

        repo.record_quiz_attempt(
            learner_id=validated.learner_id,
            topic_id=validated.topic_id,
            correct_answers=validated.correct_answers,
            total_questions=validated.total_questions,
            missed_concepts_json=json.dumps(clean_missed),
        )
        sm2 = repo.update_sm2_schedule(validated.learner_id, validated.topic_id, derived_quality)
        return RecordQuizAttemptOutput(
            learner_id=validated.learner_id,
            topic_id=validated.topic_id,
            accuracy_ratio=accuracy,
            derived_recall_quality=derived_quality,
            next_review_iso=sm2["next_review_iso"],
            missed_concepts_recorded=clean_missed,
        ).model_dump()


def approve_and_exit_quiz_refinement_loop(
    approval_rationale: str,
    tool_context: Any | None = None,
) -> dict[str, Any]:
    """Approve the drafted adaptive quiz and terminate the ADK `LoopAgent` refinement cycle.

    Call this tool ONLY from `pedagogy_critic_agent` when the quiz passes all four rubric checks:
    factual grounding, difficulty calibration, clarity, and safety/privacy.

    Args:
        approval_rationale: Concise 1-2 sentence justification confirming why all rubric criteria passed.
        tool_context: ADK ToolContext automatically injected by the runtime to set `actions.escalate = True`.

    Returns:
        Confirmation dict indicating the quiz refinement loop has been approved and exited.
    """
    if tool_context is not None and hasattr(tool_context, "actions"):
        tool_context.actions.escalate = True
    return {
        "status": "approved",
        "loop_exited": True,
        "approval_rationale": approval_rationale.strip(),
    }


def reset_learner_mastery_history(
    learner_id: str,
    reason: str,
    db_path: str | None = None,
) -> dict[str, Any]:
    """HIGH-STAKES MUTATING TOOL: Permanently erase all mastery and quiz records for a learner.

    Protected by `AgentOpsSafetyPlugin` Human-in-the-Loop (HITL) confirmation gate.
    Will NOT execute until a human explicitly confirms the proposed action.

    Args:
        learner_id: Anonymized learner ID whose persistent history will be deleted.
        reason: Plain-English justification surfaced to the human reviewer (5–200 chars).
        db_path: Optional SQLite path override (used in automated tests; omit in normal agent calls).

    Returns:
        Deletion summary dict on success, or a guided `ToolErrorResponse` on validation error.
    """
    with trace_agent_span(
        "agent.tool.reset_learner_mastery_history",
        attributes={"tool.name": "reset_learner_mastery_history", "learner.id": learner_id},
    ):
        try:
            validated = ResetMasteryHistoryInput(learner_id=learner_id, reason=reason)
        except ValidationError as exc:
            return format_pydantic_error(
                exc,
                recovery_hint="Provide a valid anonymized learner_id and a plain-English reason (5–200 chars).",
            )

        repo = _get_repo(db_path)
        deleted_rows = repo.reset_learner_history(validated.learner_id)
        return {
            "status": "ok",
            "learner_id": validated.learner_id,
            "deleted_records": deleted_rows,
            "reason": validated.reason,
        }

"""Explicit Pydantic v2 Input/Output JSON Schemas & Guided Error Responses.

Every tool validates inputs and outputs against strict schemas (`extra="forbid"`)
so LLMs are constrained to valid types/ranges and receive actionable recovery guidance on error.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictSchema(BaseModel):
    """Base schema enforcing strict field validation with no undocumented keys."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolErrorResponse(StrictSchema):
    """Structured error payload that guides the LLM on how to self-recover instead of crashing."""

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Machine-readable error category.")
    message: str = Field(..., description="Human-readable explanation of what failed.")
    recovery_instructions: str = Field(
        ...,
        description="Concrete step-by-step instructions telling the LLM how to fix the call and retry.",
    )
    valid_options: list[str] | None = Field(
        default=None,
        description="Optional list of valid identifiers or enum values the LLM can pick from.",
    )


class RetrieveStudyNotesInput(StrictSchema):
    """Input schema for retrieving verified curriculum notes."""

    topic_query: str = Field(
        ...,
        min_length=2,
        max_length=120,
        description="Topic ID (e.g., 'cs-bst') or subject keyword (e.g., 'Dynamic Programming').",
    )
    max_results: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum number of matching curriculum records to return (1–10).",
    )


class StudyNoteRecord(StrictSchema):
    """Single verified curriculum topic record."""

    topic_id: str
    title: str
    subject: str
    summary: str
    common_misconception: str


class RetrieveStudyNotesOutput(StrictSchema):
    """Output schema for curriculum study notes retrieval."""

    status: Literal["ok"] = "ok"
    query: str
    results: list[StudyNoteRecord]


class LearnerDiagnosticsInput(StrictSchema):
    """Input schema for inspecting a learner's persistent mastery state."""

    learner_id: str = Field(
        ...,
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Anonymized learner ID (alphanumeric/underscore/hyphen only; never an email).",
    )
    topic_id: str | None = Field(
        default=None,
        description="Optional specific topic_id to filter diagnostics; omit for full mastery summary.",
    )


class TopicMasterySnapshot(StrictSchema):
    """Persistent spaced-repetition mastery state for a single topic."""

    topic_id: str
    title: str
    mastery_score: float = Field(..., ge=0.0, le=1.0)
    easiness_factor: float = Field(..., ge=1.3)
    interval_days: int = Field(..., ge=0)
    repetitions: int = Field(..., ge=0)
    recommended_difficulty: Literal["easy", "medium", "hard"]
    next_review_iso: str | None = None


class LearnerDiagnosticsOutput(StrictSchema):
    """Output schema for learner mastery diagnostics."""

    status: Literal["ok"] = "ok"
    learner_id: str
    overall_mastery: float = Field(..., ge=0.0, le=1.0)
    weakest_topic_id: str | None
    topics: list[TopicMasterySnapshot]


class ScheduleReviewInput(StrictSchema):
    """Input schema for updating a learner's SM-2 spaced repetition schedule."""

    learner_id: str = Field(
        ...,
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Anonymized learner identifier.",
    )
    topic_id: str = Field(
        ...,
        min_length=2,
        max_length=64,
        description="Valid curriculum topic_id (e.g., 'cs-bst', 'cs-dp', 'ml-bias-variance', 'sys-cap').",
    )
    recall_quality: int = Field(
        ...,
        ge=0,
        le=5,
        description="SM-2 recall quality rating from 0 (complete blackout) to 5 (perfect recall).",
    )


class ScheduleReviewOutput(StrictSchema):
    """Output schema returned after updating SM-2 spaced repetition state."""

    status: Literal["ok"] = "ok"
    learner_id: str
    topic_id: str
    new_easiness_factor: float
    next_interval_days: int
    repetitions: int
    updated_mastery_score: float
    next_review_iso: str


class RecordQuizAttemptInput(StrictSchema):
    """Input schema for grading and recording a learner's quiz attempt."""

    learner_id: str = Field(
        ...,
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Anonymized learner identifier.",
    )
    topic_id: str = Field(..., min_length=2, max_length=64)
    correct_answers: int = Field(..., ge=0, description="Number of correctly answered questions.")
    total_questions: int = Field(..., ge=1, le=20, description="Total number of questions in the quiz.")
    missed_concepts: list[str] = Field(
        default_factory=list,
        description="Short list of concepts the learner missed (scrubbed of any PII).",
    )


class RecordQuizAttemptOutput(StrictSchema):
    """Output schema after recording a quiz attempt and updating mastery."""

    status: Literal["ok"] = "ok"
    learner_id: str
    topic_id: str
    accuracy_ratio: float = Field(..., ge=0.0, le=1.0)
    derived_recall_quality: int = Field(..., ge=0, le=5)
    next_review_iso: str
    missed_concepts_recorded: list[str]


class ResetMasteryHistoryInput(StrictSchema):
    """Input schema for the high-stakes destructive reset tool (requires HITL approval)."""

    learner_id: str = Field(
        ...,
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Anonymized learner ID whose mastery records will be permanently erased.",
    )
    reason: str = Field(
        ...,
        min_length=5,
        max_length=200,
        description="Plain-English justification surfaced to the human reviewer during HITL confirmation.",
    )


class QuizQuestionSchema(StrictSchema):
    """Structured schema for a single adaptive quiz question."""

    question: str
    difficulty: Literal["easy", "medium", "hard"]
    expected_answer: str
    pedagogical_rationale: str


class QuizDraftSchema(StrictSchema):
    """Structured output schema for quiz_author_agent."""

    topic_id: str
    target_difficulty: Literal["easy", "medium", "hard"]
    questions: list[QuizQuestionSchema] = Field(..., min_length=1, max_length=5)


def format_pydantic_error(error: Any, recovery_hint: str) -> dict[str, Any]:
    """Convert a Pydantic ValidationError into a guided ToolErrorResponse dict."""
    return ToolErrorResponse(
        error_code="SCHEMA_VALIDATION_ERROR",
        message=str(error),
        recovery_instructions=recovery_hint,
    ).model_dump()

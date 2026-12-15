"""Unit tests for Structured JSON Logging, Intent-vs-Outcome Capture, PII Redaction, and OTel Tracing."""

from __future__ import annotations

import json
import logging

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from study_coach.observability.logging_config import (
    PIIRedactionFilter,
    StructuredJsonFormatter,
    log_action_intent,
    log_action_outcome,
)
from study_coach.observability.tracing import configure_tracing, trace_agent_span


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def test_structured_json_logging_intent_vs_outcome_and_pii_redaction() -> None:
    logger = logging.getLogger("study_coach.test_obs")
    logger.handlers.clear()
    logger.setLevel(logging.INFO)
    logger.propagate = False

    handler = _ListHandler()
    handler.setFormatter(StructuredJsonFormatter())
    handler.addFilter(PIIRedactionFilter())
    logger.addHandler(handler)

    log_action_intent(
        logger,
        agent_name="study_coach_coordinator",
        action_type="tool_call",
        target_name="schedule_spaced_repetition_review",
        session_id="sess-log-1",
        arguments={"learner_id": "learner_001", "note": "contact secret@example.com"},
        rationale="Update SM-2 review interval",
    )
    log_action_outcome(
        logger,
        agent_name="study_coach_coordinator",
        action_type="tool_call",
        target_name="schedule_spaced_repetition_review",
        outcome_status="ok",
        latency_ms=12.4,
        session_id="sess-log-1",
    )

    assert len(handler.lines) == 2
    intent_record = json.loads(handler.lines[0])
    outcome_record = json.loads(handler.lines[1])

    assert intent_record["event"] == "agent_action_intent"
    assert intent_record["metadata"]["phase"] == "intent"
    assert "secret@example.com" not in handler.lines[0]
    assert "[REDACTED_EMAIL]" in handler.lines[0]

    assert outcome_record["event"] == "agent_action_outcome"
    assert outcome_record["metadata"]["phase"] == "outcome"
    assert outcome_record["metadata"]["outcome_status"] == "ok"


def test_opentelemetry_distributed_tracing_links_parent_and_child_spans() -> None:
    exporter = InMemorySpanExporter()
    configure_tracing(custom_exporter=exporter)

    with trace_agent_span("agent.session", attributes={"session.id": "sess-trace-1"}):
        with trace_agent_span("agent.think", attributes={"gen_ai.request.model": "gemini-2.5-pro"}):
            with trace_agent_span("agent.tool", attributes={"tool.name": "retrieve_curriculum_study_notes"}):
                pass

    spans = exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert "agent.session" in names
    assert "agent.think" in names
    assert "agent.tool" in names

    # All three spans share the exact same distributed trace_id
    trace_ids = {s.context.trace_id for s in spans}
    assert len(trace_ids) == 1

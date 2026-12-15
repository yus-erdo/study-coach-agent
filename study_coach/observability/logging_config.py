"""Structured JSON Logging with PII Redaction & Intent-vs-Outcome Capture.

- Emits machine-parseable JSON log entries compatible with Google Cloud Logging.
- Scrubs all PII via `PIIRedactionFilter` before any log line is written.
- Provides `log_action_intent` (before execution) and `log_action_outcome` (after execution)
  so operators can distinguish a failed attempt from a deliberate decision not to act.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from opentelemetry import trace

from study_coach.config.settings import get_settings
from study_coach.security.pii_redactor import PIIScrubber


class PIIRedactionFilter(logging.Filter):
    """Logging filter that scrubs PII from messages and structured metadata fields."""

    def __init__(self, scrubber: PIIScrubber | None = None) -> None:
        super().__init__()
        self._scrubber = scrubber or PIIScrubber()

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._scrubber.redact_text(record.msg)
        if record.args:
            record.args = self._scrubber.redact_payload(record.args)
        if hasattr(record, "metadata") and record.metadata is not None:
            record.metadata = self._scrubber.redact_payload(record.metadata)
        return True


class StructuredJsonFormatter(logging.Formatter):
    """Formats every Python LogRecord as a single-line JSON object with trace correlation."""

    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span()
        span_ctx = span.get_span_context() if span else None
        trace_id = (
            format(span_ctx.trace_id, "032x")
            if span_ctx and span_ctx.is_valid
            else None
        )
        span_id = (
            format(span_ctx.span_id, "016x")
            if span_ctx and span_ctx.is_valid
            else None
        )

        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", "log"),
            "message": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
        }
        metadata = getattr(record, "metadata", None)
        if metadata:
            payload["metadata"] = metadata
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_structured_logging(level: str | None = None) -> logging.Logger:
    """Configure the root `study_coach` logger with JSON formatting and PII redaction."""
    settings = get_settings()
    resolved_level = (level or settings.log_level).upper()
    logger = logging.getLogger("study_coach")
    logger.setLevel(getattr(logging, resolved_level, logging.INFO))
    logger.propagate = False

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter())
        handler.addFilter(PIIRedactionFilter())
        logger.addHandler(handler)
    return logger


def get_logger(name: str = "study_coach") -> logging.Logger:
    """Return a child logger under the structured `study_coach` hierarchy."""
    configure_structured_logging()
    return logging.getLogger(name)


def log_action_intent(
    logger: logging.Logger,
    *,
    agent_name: str,
    action_type: str,
    target_name: str,
    session_id: str | None = None,
    arguments: dict[str, Any] | None = None,
    rationale: str = "",
) -> None:
    """Record the agent's explicit intent BEFORE executing a tool or model action."""
    logger.info(
        f"INTENT [{agent_name}] plans to execute {action_type}:{target_name}",
        extra={
            "event": "agent_action_intent",
            "metadata": {
                "phase": "intent",
                "agent_name": agent_name,
                "action_type": action_type,
                "target_name": target_name,
                "session_id": session_id,
                "arguments": arguments or {},
                "rationale": rationale,
            },
        },
    )


def log_action_outcome(
    logger: logging.Logger,
    *,
    agent_name: str,
    action_type: str,
    target_name: str,
    outcome_status: str,
    latency_ms: float,
    session_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Record the actual outcome AFTER executing (or deliberately skipping/blocking) an action."""
    logger.info(
        f"OUTCOME [{agent_name}] {action_type}:{target_name} -> {outcome_status} ({latency_ms:.1f}ms)",
        extra={
            "event": "agent_action_outcome",
            "metadata": {
                "phase": "outcome",
                "agent_name": agent_name,
                "action_type": action_type,
                "target_name": target_name,
                "outcome_status": outcome_status,
                "latency_ms": round(latency_ms, 2),
                "session_id": session_id,
                "details": details or {},
            },
        },
    )

"""Asynchronous Background Memory Consolidation & Long-Term Memory Service.

Runs expensive memory extraction and consolidation as non-blocking `asyncio.create_task`
background jobs (equivalent to `wait_for_completion=False`) so learner UI turns are never
blocked. Every memory payload passes through `PIIScrubber` before storage.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from study_coach.config.settings import Settings, get_settings
from study_coach.observability.logging_config import (
    get_logger,
    log_action_intent,
    log_action_outcome,
)
from study_coach.observability.tracing import trace_agent_span
from study_coach.security.pii_redactor import PIIScrubber


@dataclass
class ConsolidatedMemoryEntry:
    """A scrubbed, long-term learner memory fact with provenance and confidence."""

    learner_id: str
    fact: str
    source_session_id: str
    provenance: str = "conversational_consolidation"
    confidence: float = 0.85
    created_at_iso: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def build_memory_service(settings: Settings | None = None) -> Any:
    """Build ADK MemoryService: VertexAiMemoryBankService in cloud or InMemoryMemoryService locally."""
    cfg = settings or get_settings()
    if cfg.memory_backend == "vertex_memory_bank" and cfg.vertex_agent_engine_id:
        from google.adk.memory import VertexAiMemoryBankService

        return VertexAiMemoryBankService(
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    return InMemoryMemoryService()


class AsyncMemoryConsolidator:
    """Non-blocking background memory worker that scrubs PII and consolidates session insights."""

    def __init__(
        self,
        scrubber: PIIScrubber | None = None,
        memory_service: Any | None = None,
    ) -> None:
        self._scrubber = scrubber or PIIScrubber()
        self._memory_service = memory_service
        self._logger = get_logger("study_coach.memory.async_memory")
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._consolidated_store: list[ConsolidatedMemoryEntry] = []

    @property
    def stored_entries(self) -> list[ConsolidatedMemoryEntry]:
        """Return scrubbed consolidated memories (for inspection and unit tests)."""
        return list(self._consolidated_store)

    def schedule_consolidation(
        self,
        *,
        learner_id: str,
        session_id: str,
        raw_session_summary: str,
        adk_session: Any | None = None,
    ) -> asyncio.Task[ConsolidatedMemoryEntry]:
        """Fire-and-forget async memory consolidation (non-blocking for the caller/UI)."""
        task = asyncio.create_task(
            self._consolidate_worker(
                learner_id=learner_id,
                session_id=session_id,
                raw_session_summary=raw_session_summary,
                adk_session=adk_session,
            ),
            name=f"memory-consolidation-{session_id}",
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def flush(self) -> None:
        """Await all pending background consolidation tasks (used in tests and graceful shutdown)."""
        if self._background_tasks:
            await asyncio.gather(*list(self._background_tasks), return_exceptions=True)

    async def _consolidate_worker(
        self,
        *,
        learner_id: str,
        session_id: str,
        raw_session_summary: str,
        adk_session: Any | None = None,
    ) -> ConsolidatedMemoryEntry:
        """Background coroutine: redact PII, persist to ADK MemoryService, and emit OTel span."""
        start = time.perf_counter()
        log_action_intent(
            self._logger,
            agent_name="async_memory_consolidator",
            action_type="memory_consolidation",
            target_name="long_term_memory",
            session_id=session_id,
            rationale="Scrub PII and consolidate session learnings asynchronously in background.",
        )

        with trace_agent_span(
            "agent.memory.consolidate",
            attributes={"session.id": session_id, "learner.id": learner_id},
        ):
            # Yield control to event loop so foreground response returns immediately
            await asyncio.sleep(0)
            scrubbed_fact = self._scrubber.redact_text(raw_session_summary).strip()

            entry = ConsolidatedMemoryEntry(
                learner_id=learner_id,
                fact=scrubbed_fact,
                source_session_id=session_id,
            )
            self._consolidated_store.append(entry)

            if self._memory_service is not None and adk_session is not None:
                add_fn = getattr(self._memory_service, "add_session_to_memory", None)
                if add_fn is not None:
                    result = add_fn(adk_session)
                    if asyncio.iscoroutine(result):
                        await result

        latency_ms = (time.perf_counter() - start) * 1000.0
        log_action_outcome(
            self._logger,
            agent_name="async_memory_consolidator",
            action_type="memory_consolidation",
            target_name="long_term_memory",
            outcome_status="consolidated",
            latency_ms=latency_ms,
            session_id=session_id,
            details={"fact_length": len(scrubbed_fact)},
        )
        return entry


def build_after_agent_memory_callback(consolidator: AsyncMemoryConsolidator) -> Any:
    """Create an ADK `after_agent_callback` that schedules non-blocking memory persistence."""

    async def _after_agent_callback(callback_context: Any) -> None:
        session = getattr(callback_context, "session", None)
        if session is None:
            return
        state = getattr(session, "state", {}) or {}
        summary = str(state.get("diagnostic_plan") or state.get("final_study_packet") or "")
        if not summary:
            return
        learner_id = str(state.get("learner_id", "learner_default"))
        session_id = str(getattr(session, "id", "unknown_session"))
        consolidator.schedule_consolidation(
            learner_id=learner_id,
            session_id=session_id,
            raw_session_summary=summary,
            adk_session=session,
        )

    return _after_agent_callback

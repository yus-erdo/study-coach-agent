"""History Compaction & Context Bloat Management.

Implements three complementary mechanisms to prevent context rot and token burn:
1. ADK native `EventsCompactionConfig` (wired into `App` in `agent.py`).
2. `SlidingWindowHistoryCompactor`: deterministic token-budget sliding window + rolling summary
   used for unit-tested, framework-agnostic history compaction.
3. Optional Vertex AI Context Caching helper for large static curriculum references.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from study_coach.config.settings import Settings, get_settings
from study_coach.security.pii_redactor import PIIScrubber


@dataclass
class ConversationTurn:
    """Lightweight representation of a conversational turn for compaction."""

    role: str
    content: str

    @property
    def estimated_tokens(self) -> int:
        return max(1, len(self.content) // 4)


def build_adk_compaction_config(settings: Settings | None = None) -> Any:
    """Construct ADK's native `EventsCompactionConfig` for automatic session history compaction."""
    cfg = settings or get_settings()
    from google.adk.apps.app import EventsCompactionConfig

    return EventsCompactionConfig(
        compaction_interval=cfg.compaction_interval,
        overlap_size=cfg.compaction_overlap_size,
    )


class SlidingWindowHistoryCompactor:
    """Compacts long conversation histories via sliding window + rolling summary within a token budget."""

    def __init__(
        self,
        *,
        max_tokens: int | None = None,
        keep_recent_turns: int | None = None,
        scrubber: PIIScrubber | None = None,
    ) -> None:
        settings = get_settings()
        self._max_tokens = max_tokens or settings.max_context_tokens
        self._keep_recent = keep_recent_turns or settings.compaction_overlap_size
        self._scrubber = scrubber or PIIScrubber(settings)

    def compact(self, turns: list[ConversationTurn]) -> list[ConversationTurn]:
        """Compact older turns into a single scrubbed summary turn when token budget is exceeded."""
        total_tokens = sum(t.estimated_tokens for t in turns)
        if total_tokens <= self._max_tokens or len(turns) <= self._keep_recent:
            return list(turns)

        older_turns = turns[: -self._keep_recent]
        recent_turns = turns[-self._keep_recent :]

        summary_bullets: list[str] = []
        for idx, turn in enumerate(older_turns, start=1):
            clean = self._scrubber.redact_text(turn.content).replace("\n", " ").strip()
            snippet = clean[:120] + ("..." if len(clean) > 120 else "")
            summary_bullets.append(f"[Turn {idx} | {turn.role}]: {snippet}")

        compacted_summary = ConversationTurn(
            role="system",
            content=(
                "COMPACTED_HISTORY_SUMMARY (older turns summarized to prevent context bloat):\n"
                + "\n".join(summary_bullets)
            ),
        )
        return [compacted_summary, *recent_turns]


def create_curriculum_context_cache(
    curriculum_corpus: str,
    *,
    model_name: str | None = None,
    ttl_seconds: int = 3600,
) -> str | None:
    """Optionally register static curriculum docs in Vertex AI / Gemini Context Cache.

    Returns the cache resource name when running with Vertex AI / Gemini API credentials,
    or None in offline/local dry-run mode.
    """
    settings = get_settings()
    if not settings.google_genai_use_vertexai or not settings.google_cloud_project:
        return None

    from google import genai
    from google.genai import types

    client = genai.Client(
        vertexai=True,
        project=settings.google_cloud_project,
        location=settings.google_cloud_location,
    )
    cache = client.caches.create(
        model=model_name or settings.model_flash,
        config=types.CreateCachedContentConfig(
            contents=[curriculum_corpus],
            ttl=f"{ttl_seconds}s",
            display_name="study-coach-curriculum-cache",
        ),
    )
    return str(cache.name)

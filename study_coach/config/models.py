"""Strategic Model Routing & Retry Configuration.

Routes each agent task to the optimal Gemini model tier for quality vs. cost/latency:
- PRO tier: Complex planning, root coordination, pedagogy critique, adaptive quiz authoring.
- FLASH tier: Fast curriculum retrieval, mastery diagnostics, and final packet synthesis.
- FLASH_LITE tier: High-volume guardrails, safety classification, and history compaction.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from study_coach.config.settings import Settings, get_settings


class TaskComplexity(StrEnum):
    """Semantic routing tiers mapped to specific Gemini model families."""

    PLANNING_AND_CRITIQUE = "pro"
    FAST_EXECUTION = "flash"
    GUARDRAILS_AND_COMPACTION = "flash_lite"


class ModelRouter:
    """Selects the optimal Gemini model and retry policy for each specialized agent."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def model_name_for(self, tier: TaskComplexity) -> str:
        """Return the configured Gemini model identifier for a given task complexity tier."""
        if tier == TaskComplexity.PLANNING_AND_CRITIQUE:
            return self._settings.model_pro
        if tier == TaskComplexity.FAST_EXECUTION:
            return self._settings.model_flash
        return self._settings.model_flash_lite

    def build_adk_model(self, tier: TaskComplexity) -> Any:
        """Construct an ADK Gemini model wrapper with exponential backoff retry options."""
        from google.adk.models.google_llm import Gemini
        from google.genai import types

        retry_config = types.HttpRetryOptions(
            attempts=4,
            exp_base=2,
            initial_delay=1,
            http_status_codes=[429, 500, 503, 504],
        )
        return Gemini(model=self.model_name_for(tier), retry_options=retry_config)

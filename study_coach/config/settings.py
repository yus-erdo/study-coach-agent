"""Application settings loaded strictly from environment variables (no hardcoded secrets)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration for the Study Coach Agent."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="study_coach_agent")
    app_env: Literal["local", "staging", "production"] = Field(default="local")
    agent_role: Literal["viewer", "tutor", "admin"] = Field(default="tutor")
    log_level: str = Field(default="INFO")

    # Gemini / Vertex AI settings
    google_genai_use_vertexai: bool = Field(default=False)
    google_cloud_project: str = Field(default="")
    google_cloud_location: str = Field(default="us-central1")

    # Strategic Model Routing tiers
    model_pro: str = Field(default="gemini-2.5-pro")
    model_flash: str = Field(default="gemini-2.5-flash")
    model_flash_lite: str = Field(default="gemini-2.5-flash-lite")

    # Secret Manager configuration
    use_secret_manager: bool = Field(default=False)
    gemini_api_key_secret_name: str = Field(default="study-coach-gemini-api-key")

    # Persistent Session, Knowledge Base & Memory
    session_db_url: str = Field(default="sqlite+aiosqlite:///./data/study_coach_sessions.db")
    knowledge_db_path: str = Field(default="./data/study_kb.db")
    memory_backend: Literal["in_memory", "vertex_memory_bank"] = Field(default="in_memory")
    vertex_agent_engine_id: str = Field(default="")

    # History Compaction controls
    compaction_interval: int = Field(default=6, ge=2, le=50)
    compaction_overlap_size: int = Field(default=2, ge=1, le=10)
    max_context_tokens: int = Field(default=16000, ge=1000)

    # Observability & Security
    enable_cloud_trace: bool = Field(default=False)
    otel_exporter_otlp_endpoint: str = Field(default="")
    trace_sample_rate: float = Field(default=0.10, ge=0.0, le=1.0)
    use_cloud_dlp: bool = Field(default=False)
    policy_file_path: str = Field(default="policies.yaml")

    # A2A Server (bind loopback by default; override via A2A_HOST env var in containers)
    a2a_host: str = Field(default="127.0.0.1")
    a2a_port: int = Field(default=8001)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings."""
    return Settings()

"""Secure Secret Management via Google Cloud Secret Manager with local env fallback.

Ensures zero hardcoded API keys anywhere in the codebase. In staging/production,
secrets are fetched from Google Cloud Secret Manager using ADC/Workload Identity.
"""

from __future__ import annotations

import os
from functools import lru_cache

from study_coach.config.settings import Settings, get_settings


class SecretResolutionError(RuntimeError):
    """Raised when a required secret cannot be resolved from Secret Manager or environment."""


class SecretManagerClient:
    """Fetches secrets from Google Cloud Secret Manager in cloud envs or env vars locally."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def get_secret(
        self,
        secret_name: str,
        env_fallback_var: str,
        version: str = "latest",
        required: bool = False,
    ) -> str | None:
        """Resolve a secret without ever logging its plaintext value.

        Args:
            secret_name: Secret ID in Google Cloud Secret Manager.
            env_fallback_var: Environment variable name used for local development.
            version: Secret version identifier (defaults to 'latest').
            required: If True, raise SecretResolutionError when unavailable.

        Returns:
            The secret payload string, or None if optional and not configured.
        """
        if self._settings.use_secret_manager:
            value = self._fetch_from_gcp_secret_manager(secret_name, version)
            if value:
                return value

        env_val = os.getenv(env_fallback_var)
        if env_val:
            return env_val

        if required:
            raise SecretResolutionError(
                f"Secret '{secret_name}' not found in Secret Manager or env '{env_fallback_var}'."
            )
        return None

    def _fetch_from_gcp_secret_manager(self, secret_name: str, version: str) -> str | None:
        """Fetch a secret version from Google Cloud Secret Manager."""
        if not self._settings.google_cloud_project:
            raise SecretResolutionError(
                "GOOGLE_CLOUD_PROJECT must be set when USE_SECRET_MANAGER=TRUE."
            )
        from google.cloud import secretmanager  # Lazy import so local dev works without GCP creds

        client = secretmanager.SecretManagerServiceClient()
        resource_name = (
            f"projects/{self._settings.google_cloud_project}/secrets/{secret_name}/versions/{version}"
        )
        response = client.access_secret_version(request={"name": resource_name})
        return response.payload.data.decode("utf-8").strip()

    def inject_runtime_credentials(self) -> None:
        """Populate GOOGLE_API_KEY in process env from Secret Manager when not using Vertex AI."""
        if self._settings.google_genai_use_vertexai:
            return
        api_key = self.get_secret(
            secret_name=self._settings.gemini_api_key_secret_name,
            env_fallback_var="GOOGLE_API_KEY",
            required=False,
        )
        if api_key and not os.getenv("GOOGLE_API_KEY"):
            os.environ["GOOGLE_API_KEY"] = api_key


@lru_cache(maxsize=1)
def get_secret_client() -> SecretManagerClient:
    """Return a cached SecretManagerClient instance."""
    return SecretManagerClient()

"""Active PII Redaction & Context Hygiene (Regex + Optional Google Cloud DLP API).

Scrubs sensitive data before storage in structured logs, session memory, or external tool calls.
Also provides `resolve_context` for `[[VARIABLE_NAME]]` placeholder substitution so sensitive
values never need to be hardcoded into prompts or test fixtures.
"""

from __future__ import annotations

import os
import re
from typing import Any

from study_coach.config.settings import Settings, get_settings

PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "PHONE",
        re.compile(r"\b(?:\+?\d{1,3}[\s\-.]?)?(?:\(?\d{3}\)?[\s\-.]?)\d{3}[\s\-.]?\d{4}\b"),
        "[REDACTED_PHONE]",
    ),
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "API_KEY",
        re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z]{20,}|ghp_[0-9A-Za-z]{20,})\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b"),
        "[REDACTED_CARD]",
    ),
]


class PIIScrubber:
    """Scrubs PII from text and nested dicts/lists using deterministic regex + optional Cloud DLP."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def redact_text(self, text: str) -> str:
        """Redact sensitive PII patterns from a string.

        When `USE_CLOUD_DLP=TRUE` and `GOOGLE_CLOUD_PROJECT` is configured, delegates first
        to Google Cloud Data Loss Prevention (DLP) API before applying local defense-in-depth regex.
        """
        if not text:
            return text

        sanitized = text
        if self._settings.use_cloud_dlp and self._settings.google_cloud_project:
            sanitized = self._redact_with_cloud_dlp(sanitized)

        for _, pattern, replacement in PII_PATTERNS:
            sanitized = pattern.sub(replacement, sanitized)
        return sanitized

    def redact_payload(self, value: Any) -> Any:
        """Recursively scrub strings inside dicts, lists, and tuples."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {k: self.redact_payload(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_payload(item) for item in value)
        return value

    def contains_pii(self, text: str) -> bool:
        """Return True if any deterministic PII pattern is detected in `text`."""
        return any(pattern.search(text) for _, pattern, _ in PII_PATTERNS)

    def _redact_with_cloud_dlp(self, text: str) -> str:
        """De-identify PII using Google Cloud Sensitive Data Protection (Cloud DLP)."""
        from google.cloud import dlp_v2  # Lazy import so local dev works without GCP creds

        client = dlp_v2.DlpServiceClient()
        parent = f"projects/{self._settings.google_cloud_project}"
        inspect_config = {
            "info_types": [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "US_SOCIAL_SECURITY_NUMBER"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "PERSON_NAME"},
            ]
        }
        deidentify_config: dict[str, Any] = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        response = client.deidentify_content(
            request={
                "parent": parent,
                "deidentify_config": deidentify_config,
                "inspect_config": inspect_config,
                "item": {"value": text},
            }
        )
        return str(response.item.value)


def resolve_context(
    template_str: str,
    override_state: dict[str, Any] | None = None,
) -> str:
    """Context Hygiene utility replacing `[[VARIABLE_NAME]]` placeholders at execution time.

    Prevents 'Context Hallucination' by keeping sensitive identifiers out of system prompts
    and resolving them only inside validated middleware from runtime state or environment vars.
    """
    if not template_str:
        return ""
    state = override_state or {}

    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1).strip()
        if var_name in state and state[var_name] is not None:
            return str(state[var_name])
        if var_name in os.environ and os.environ[var_name]:
            return os.environ[var_name]
        return match.group(0)

    return re.sub(r"\[\[([^\]]+)\]\]", _replace, template_str)

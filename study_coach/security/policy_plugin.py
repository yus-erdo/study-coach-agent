"""Reusable ADK Guardrails, Hybrid Policy Server & Human-in-the-Loop (HITL) Plugin.

Implements `AgentOpsSafetyPlugin` providing:
1. Structural Gating (`policies.yaml`): role & environment tool allowlists.
2. Semantic Input Guardrails: blocks prompt injection & oversized payloads before LLM calls.
3. Human-in-the-Loop (HITL) Hooks: halts high-stakes tools (e.g., `reset_learner_mastery_history`)
   until explicit human confirmation is granted (`tool_context.request_confirmation`).
4. Active PII Redaction on model outputs.
5. Intent-vs-Outcome structured logging and OpenTelemetry span tracking for every tool call.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import yaml

from study_coach.config.settings import Settings, get_settings
from study_coach.observability.logging_config import (
    get_logger,
    log_action_intent,
    log_action_outcome,
)
from study_coach.observability.tracing import trace_agent_span
from study_coach.schemas.models import ToolErrorResponse
from study_coach.security.pii_redactor import PIIScrubber


class PolicyEngine:
    """Loads and evaluates deterministic structural & semantic rules from `policies.yaml`."""

    def __init__(self, policy_path: str | Path = "policies.yaml") -> None:
        self._path = Path(policy_path)
        self._config: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        with self._path.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}

    def is_tool_allowed(self, tool_name: str, *, env: str, role: str) -> bool:
        """Check deterministic environment blocks and role allowlists."""
        env_cfg = self._config.get("environments", {}).get(env, {})
        if tool_name in env_cfg.get("blocked_tools", []):
            return False

        role_allows = self._config.get("roles", {}).get(role, {}).get("allowed_tools", [])
        if "*" in role_allows or tool_name in role_allows:
            return True
        return False

    def requires_hitl_confirmation(self, tool_name: str, *, env: str) -> bool:
        """Return True if a tool requires explicit human-in-the-loop approval before running."""
        env_cfg = self._config.get("environments", {}).get(env, {})
        return tool_name in env_cfg.get("hitl_required_tools", [])

    def detect_prompt_injection(self, text: str) -> str | None:
        """Return the matched blocked pattern if a prompt-injection attempt is detected."""
        lowered = text.lower()
        guardrails = self._config.get("semantic_guardrails", {})
        max_chars = int(guardrails.get("max_input_chars", 12000))
        if len(text) > max_chars:
            return f"input_exceeds_max_chars({max_chars})"
        for pattern in guardrails.get("blocked_patterns", []):
            if pattern.lower() in lowered:
                return str(pattern)
        return None


class AgentOpsSafetyPlugin:
    """Reusable ADK callback/plugin bundle enforcing Security, HITL, PII, and Observability."""

    def __init__(
        self,
        settings: Settings | None = None,
        policy_engine: PolicyEngine | None = None,
        scrubber: PIIScrubber | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._policy = policy_engine or PolicyEngine(self._settings.policy_file_path)
        self._scrubber = scrubber or PIIScrubber(self._settings)
        self._logger = get_logger("study_coach.security.policy_plugin")
        self._tool_start_times: dict[str, float] = {}

    def check_user_input(self, text: str, *, agent_name: str, session_id: str | None = None) -> dict[str, Any] | None:
        """Validate user input against prompt-injection rules before invoking the LLM."""
        start = time.perf_counter()
        log_action_intent(
            self._logger,
            agent_name=agent_name,
            action_type="model_call",
            target_name="input_guardrail",
            session_id=session_id,
            rationale="Screen prompt for injection patterns and size limits.",
        )
        violation = self._policy.detect_prompt_injection(text)
        latency_ms = (time.perf_counter() - start) * 1000.0
        if violation:
            log_action_outcome(
                self._logger,
                agent_name=agent_name,
                action_type="model_call",
                target_name="input_guardrail",
                outcome_status="blocked_policy_violation",
                latency_ms=latency_ms,
                session_id=session_id,
                details={"violation": violation},
            )
            return {
                "status": "blocked",
                "reason": "Input blocked by AgentOpsSafetyPlugin prompt-injection guardrail.",
                "violation": violation,
            }
        log_action_outcome(
            self._logger,
            agent_name=agent_name,
            action_type="model_call",
            target_name="input_guardrail",
            outcome_status="allowed",
            latency_ms=latency_ms,
            session_id=session_id,
        )
        return None

    def before_model_callback(self, callback_context: Any, llm_request: Any) -> Any:
        """ADK before_model_callback: blocks prompt injections before reaching Gemini."""
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        session_id = getattr(getattr(callback_context, "session", None), "id", None)

        combined_text = self._extract_request_text(llm_request)
        with trace_agent_span(
            "agent.think.guardrail",
            attributes={"agent.name": agent_name, "session.id": session_id or ""},
        ):
            blocked = self.check_user_input(combined_text, agent_name=agent_name, session_id=session_id)
            if blocked:
                from google.adk.models.llm_response import LlmResponse
                from google.genai import types

                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text=(
                                    "I cannot process this request because it triggered a safety policy "
                                    "guardrail. Please rephrase your study question directly."
                                )
                            )
                        ],
                    )
                )
        return None

    def after_model_callback(self, callback_context: Any, llm_response: Any) -> Any:
        """ADK after_model_callback: actively scrubs PII from model text before returning."""
        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            text = getattr(part, "text", None)
            if isinstance(text, str) and self._scrubber.contains_pii(text):
                part.text = self._scrubber.redact_text(text)
        return None

    def check_tool_call(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        agent_name: str = "study_coach",
        session_id: str | None = None,
        human_confirmed: bool = False,
    ) -> dict[str, Any] | None:
        """Enforce structural RBAC policy and HITL confirmation gate for a tool call.

        Returns None if execution should proceed, or a guided ToolErrorResponse / HITL pause dict.
        """
        self._tool_start_times[f"{session_id}:{tool_name}"] = time.perf_counter()
        log_action_intent(
            self._logger,
            agent_name=agent_name,
            action_type="tool_call",
            target_name=tool_name,
            session_id=session_id,
            arguments=args,
            rationale="Validate RBAC allowlist and HITL confirmation gate before tool execution.",
        )

        # 1. Deterministic Structural Gating (Environment & Role)
        if not self._policy.is_tool_allowed(
            tool_name,
            env=self._settings.app_env,
            role=self._settings.agent_role,
        ):
            log_action_outcome(
                self._logger,
                agent_name=agent_name,
                action_type="tool_call",
                target_name=tool_name,
                outcome_status="denied_rbac",
                latency_ms=0.0,
                session_id=session_id,
                details={"role": self._settings.agent_role, "env": self._settings.app_env},
            )
            return ToolErrorResponse(
                error_code="POLICY_TOOL_DENIED",
                message=f"Tool '{tool_name}' is not permitted for role '{self._settings.agent_role}'.",
                recovery_instructions="Use an approved read-only tool or ask a tutor/admin to perform this action.",
            ).model_dump()

        # 2. Explicit Human-in-the-Loop (HITL) Interruption Gate for High-Stakes Tools
        if self._policy.requires_hitl_confirmation(tool_name, env=self._settings.app_env) and not human_confirmed:
            log_action_outcome(
                self._logger,
                agent_name=agent_name,
                action_type="tool_call",
                target_name=tool_name,
                outcome_status="paused_awaiting_human_confirmation",
                latency_ms=0.0,
                session_id=session_id,
                details={"hitl_required": True},
            )
            return {
                "status": "confirmation_required",
                "error_code": "HITL_APPROVAL_REQUIRED",
                "message": (
                    f"High-stakes action '{tool_name}' paused pending explicit human confirmation."
                ),
                "proposed_action_summary": (
                    f"Tool '{tool_name}' will modify or erase persistent learner records "
                    f"with arguments: {self._scrubber.redact_payload(args)}."
                ),
                "recovery_instructions": (
                    "Present the proposed_action_summary to the human user and ask for explicit approval "
                    "before retrying with confirmation granted."
                ),
            }
        return None

    def before_tool_callback(self, tool: Any, args: dict[str, Any], tool_context: Any) -> dict[str, Any] | None:
        """ADK before_tool_callback wiring structural gating and ADK ToolConfirmation HITL hook."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "study_coach")
        session_id = getattr(getattr(tool_context, "session", None), "id", None)

        # Check ADK native ToolConfirmation state if present
        tool_confirmation = getattr(tool_context, "tool_confirmation", None)
        human_confirmed = bool(getattr(tool_confirmation, "confirmed", False))

        if (
            self._policy.requires_hitl_confirmation(tool_name, env=self._settings.app_env)
            and not human_confirmed
            and hasattr(tool_context, "request_confirmation")
        ):
            tool_context.request_confirmation(
                hint=(
                    f"Confirm high-stakes action '{tool_name}' with arguments: "
                    f"{self._scrubber.redact_payload(args)}"
                ),
                payload={"tool_name": tool_name, "args": self._scrubber.redact_payload(args)},
            )

        return self.check_tool_call(
            tool_name,
            args,
            agent_name=agent_name,
            session_id=session_id,
            human_confirmed=human_confirmed,
        )

    def after_tool_callback(
        self,
        tool: Any,
        args: dict[str, Any],
        tool_context: Any,
        tool_response: dict[str, Any],
    ) -> dict[str, Any] | None:
        """ADK after_tool_callback recording structured execution outcome and latency."""
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "study_coach")
        session_id = getattr(getattr(tool_context, "session", None), "id", None)
        key = f"{session_id}:{tool_name}"
        start = self._tool_start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - start) * 1000.0
        status = (
            str(tool_response.get("status", "ok"))
            if isinstance(tool_response, dict)
            else "ok"
        )
        log_action_outcome(
            self._logger,
            agent_name=agent_name,
            action_type="tool_call",
            target_name=tool_name,
            outcome_status=status,
            latency_ms=latency_ms,
            session_id=session_id,
        )
        return None

    @staticmethod
    def _extract_request_text(llm_request: Any) -> str:
        """Extract concatenated user text from an ADK LlmRequest for input screening."""
        contents = getattr(llm_request, "contents", None) or []
        chunks: list[str] = []
        for content in contents:
            if getattr(content, "role", None) == "user":
                for part in getattr(content, "parts", None) or []:
                    text = getattr(part, "text", None)
                    if isinstance(text, str):
                        chunks.append(text)
        return "\n".join(chunks)

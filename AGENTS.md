# Study Coach Agent — Shared Agent Instructions (`AGENTS.md`)

## Project Purpose
This repository implements **Study Coach Agent**, a strictly synthetic *Agents for Good* personal study tutor built with **Google ADK (Python)**, **MCP**, **A2A**, **OpenTelemetry**, and **AgentOps CI/CD**.

## Architectural Invariants
1. **Zero Hardcoded Secrets:** All API keys and credentials MUST come from `study_coach.config.secrets.SecretManagerClient` (Google Cloud Secret Manager in prod, env vars locally).
2. **Strict Tool Contracts:** Every tool MUST use descriptive verb-noun names, Google-style docstrings, Pydantic v2 input/output schemas, and guided `ToolErrorResponse` returns (never raw unhandled exceptions).
3. **Structured Observability:** Never use `print()` in `study_coach/`. Use `study_coach.observability.logging_config.get_logger()` with intent-before-action and outcome-after logging, and wrap operations in OpenTelemetry spans.
4. **PII Redaction First:** All log records and async memory writes MUST pass through `study_coach.security.pii_redactor.PIIScrubber`.
5. **HITL for High-Stakes Mutations:** Destructive or external actions (e.g., `reset_learner_mastery_history`) MUST require explicit human confirmation via `AgentOpsSafetyPlugin`.
6. **Spec-Driven Changes:** Keep `specs/study_coach_spec.md` and `tests/evals/` in sync with any behavioral changes.

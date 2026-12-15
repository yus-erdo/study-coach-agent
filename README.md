# Study Coach Agent (`study-coach-agent`)

> **Track:** Agents for Good — Personal Study Coach & Adaptive Quiz Tutor  
> **Stack:** Google ADK (Python), Gemini Strategic Model Routing, MCP, A2A, OpenTelemetry, Pydantic v2, SQLite / Vertex AI Memory Bank, Terraform, GitHub Actions & Cloud Build.  
> **Synthetic Data Notice:** All curriculum topics, learner IDs, and evaluation fixtures in this repository are 100% synthetic. No internal, customer, or production data or credentials are included.

---

## Problem & Solution

**Problem:** Learners studying technical subjects (Computer Science, Machine Learning, Distributed Systems) struggle to pinpoint their true misconceptions, schedule optimal spaced-repetition reviews, and practice with difficulty-calibrated questions.

**Solution:** **Study Coach Agent** is a production-grade, multi-agent tutoring system built with **Google Agent Development Kit (ADK)**. Rather than relying on a monolithic prompt, it orchestrates specialized agents for concurrent curriculum retrieval and mastery diagnostics, an iterative **Author ⇆ Critic self-evaluation loop**, persistent SM-2 spaced repetition, non-blocking async long-term memory consolidation, Human-in-the-Loop (HITL) safety gates, OpenTelemetry distributed tracing, and automated CI/CD evaluation gates.

---

## Architecture

```mermaid
flowchart TD
    U["Learner (adk web / CLI / A2A Client)"] --> C["study_coach_coordinator (PRO tier)"]
    C -->|Safety & HITL Callbacks| SP["AgentOpsSafetyPlugin (policies.yaml + PII Redactor + HITL)"]
    C -->|Delegates full study session| SEQ["adaptive_study_pipeline (SequentialAgent)"]

    subgraph SEQ["adaptive_study_pipeline (SequentialAgent)"]
        direction TB
        PAR["diagnostic_and_research_stage (ParallelAgent)"]
        PAR --> R["curriculum_research_agent (FLASH) -> state[concept_notes]"]
        PAR --> D["mastery_diagnostic_agent (FLASH) -> state[diagnostic_plan]"]
        R & D --> LOOP["quiz_refinement_loop (LoopAgent, max=3)"]
        LOOP --> QA["quiz_author_agent (PRO) -> state[practice_quiz]"]
        QA --> PC["pedagogy_critic_agent (PRO) -> self-eval + exit_loop"]
        PC -->|Needs revision| QA
        PC -->|APPROVED| SYN["study_session_synthesizer (FLASH) -> state[final_study_packet]"]
    end

    R --> MCP["MCP Server (mcp_server/study_kb_server.py)"]
    D --> DB[("Persistent SQLite / Cloud SQL")]
    SYN -->|after_agent_callback (async)| MEM["AsyncMemoryConsolidator -> PII Scrub -> MemoryService / Memory Bank"]
    C --> OTEL["OpenTelemetry Tracing & Structured JSON Logs -> Cloud Trace / Logging"]
```

---

## AgentOps Code Review Matrix Mapping (19 Criteria / 95 Points)

| Category | Criteria | Implementation Evidence |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | **Comprehensive Tool Docstrings** | Google-style docstrings (`Args`, `Returns`, usage guidance) on every tool in `study_coach/tools/study_tools.py` & `mcp_server/study_kb_server.py`. |
| | **Descriptive Naming** | Explicit verb-noun names: `retrieve_curriculum_study_notes`, `get_learner_mastery_diagnostics`, `schedule_spaced_repetition_review`, `record_quiz_attempt_and_score`, `approve_and_exit_quiz_refinement_loop`, `reset_learner_mastery_history`. |
| | **Explicit JSON Schemas** | Strict Pydantic v2 `BaseModel` (`extra="forbid"`) input/output schemas in `study_coach/schemas/models.py` + explicit MCP `inputSchema` in `mcp_server/study_kb_server.py`. |
| | **Guided Error Handling** | `ToolErrorResponse` with `error_code`, `valid_options`, and actionable `recovery_instructions` in `study_coach/schemas/models.py` and every tool. |
| **2. Context & Memory** | **Robust System Instructions** | Explicit constitutions (persona, pedagogy, tool contracts, safety boundaries) in `study_coach/prompts/constitution.py`, `specs/study_coach_spec.md`, and `AGENTS.md`. |
| | **History Compaction** | ADK `EventsCompactionConfig` wired into `App` (`study_coach/agent.py`), `SlidingWindowHistoryCompactor`, and Vertex AI Context Cache helper in `study_coach/memory/compaction.py`. |
| | **Persistent Session State** | ADK `DatabaseSessionService` (SQLite / Cloud SQL) / `VertexAiSessionService` + persistent SQLite knowledge & mastery repository in `study_coach/memory/session_store.py`. |
| | **Async Memory Operations** | Non-blocking `asyncio.create_task` background consolidation (`AsyncMemoryConsolidator`) triggered by `after_agent_callback` in `study_coach/memory/async_memory.py`. |
| **3. Orchestration & Logic** | **Multi-Agent Patterns** | Coordinator + `SequentialAgent` + `ParallelAgent` + `LoopAgent` (with `approve_and_exit_quiz_refinement_loop`) in `study_coach/agent.py`, plus A2A exposure in `study_coach/a2a_server.py`. |
| | **Strategic Model Routing** | `ModelRouter` (`study_coach/config/models.py`) routing `MODEL_PRO` (coordination/authoring/critique), `MODEL_FLASH` (retrieval/diagnostics/synthesis), and `MODEL_FLASH_LITE` (guardrails/compaction) with `HttpRetryOptions`. |
| | **Guardrails & Policy Plugins** | `AgentOpsSafetyPlugin` (`study_coach/security/policy_plugin.py`) enforcing `policies.yaml` RBAC/prompt-injection guardrails + `pedagogy_critic_agent` self-evaluation loop. |
| | **Human-in-the-Loop Hooks** | Explicit HITL gate (`tool_context.request_confirmation` + `HITL_APPROVAL_REQUIRED` halt) for destructive `reset_learner_mastery_history` in `study_coach/security/policy_plugin.py`. |
| **4. Observability & Tracing** | **Structured JSON Logging** | `StructuredJsonFormatter` with trace/span ID correlation in `study_coach/observability/logging_config.py` (zero `print()` statements). |
| | **Intent vs. Outcome Capture** | Explicit `log_action_intent` (before action) and `log_action_outcome` (after action/block) wired into `AgentOpsSafetyPlugin` and `AsyncMemoryConsolidator`. |
| | **Distributed Tracing** | OpenTelemetry `TracerProvider` (`study_coach/observability/tracing.py`) linking `agent.session` → `agent.think` → `agent.tool` → `agent.memory` spans to Google Cloud Trace / OTLP. |
| | **PII Redaction** | Active `PIIScrubber` (regex + optional Google Cloud DLP API) + `resolve_context` (`[[PLACEHOLDER]]`) wired into logging (`PIIRedactionFilter`), memory consolidation, and `after_model_callback` in `study_coach/security/pii_redactor.py`. |
| **5. Infrastructure & CI/CD** | **Automated Evaluation Suites** | Golden ADK evalset (`tests/evals/study_coach.evalset.json`) + `pytest` regression & adversarial safety harness (`tests/evals/test_agent_evals.py`) gated in CI. |
| | **Infrastructure as Code** | Terraform (`terraform/main.tf`, `variables.tf`, `outputs.tf`) for Cloud Run (Canary split), Artifact Registry, Secret Manager, least-privilege IAM, plus `agents-cli` & CI/CD workflows (`.github/workflows/`, `.cloudbuild/`). |
| | **Secure Secret Management** | Zero hardcoded keys; `SecretManagerClient` (`study_coach/config/secrets.py`) fetches from Google Cloud Secret Manager in prod with env fallback locally + Cloud Run `secret_key_ref` injection. |

---

## Quickstart

### 1. Local Setup (Python 3.11+ & `uv`)
```bash
cp .env.example .env
# Add your synthetic/dev GOOGLE_API_KEY in .env (never commit .env)
uv sync --extra dev
```

### 2. Run Locally with ADK Web UI or A2A Server
```bash
# Interactive ADK Web UI (includes Trace & Eval tabs)
uv run adk web .

# Expose Study Coach over Agent2Agent (A2A) at http://localhost:8001/.well-known/agent-card.json
uv run uvicorn study_coach.a2a_server:a2a_app --host 0.0.0.0 --port 8001
```

### 3. Run Automated Tests, Security Scans & Evaluations
```bash
make lint           # ruff check + format check
make typecheck      # mypy static typing
make security-scan  # bandit SAST + pip-audit SCA
make test           # unit tests (tools, schemas, PII, HITL, compaction, OTel)
make eval           # golden evalset & adversarial regression suite
make adk-eval       # native ADK eval CLI (requires GOOGLE_API_KEY)
```

### 4. Lifecycle Workflows with `google-agents-cli` (`agents-cli`)
This project follows Google's **AgentOps / GEAP** workflow and can be driven end-to-end via `agents-cli`:
```bash
# Install ADK lifecycle skills into your coding agent (Antigravity CLI, Gemini CLI, etc.)
uvx google-agents-cli setup

# Interactive local testing playground
agents-cli playground

# Run evaluation suite against golden datasets
agents-cli eval run --evalset tests/evals/study_coach.evalset.json

# Deploy to Cloud Run or Vertex AI Agent Engine
agents-cli deploy --project="$GOOGLE_CLOUD_PROJECT" --region="$GOOGLE_CLOUD_LOCATION"
```

### 5. Deploy Infrastructure via Terraform
```bash
cd terraform
terraform init
terraform plan \
  -var="project_id=$GOOGLE_CLOUD_PROJECT" \
  -var="container_image=us-central1-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/study-coach-agent-repo/study-coach:latest"
terraform apply
```

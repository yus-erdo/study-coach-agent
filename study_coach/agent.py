"""Study Coach Multi-Agent ADK Architecture.

Orchestrates specialized ADK agents with Strategic Model Routing, Guardrails, HITL,
History Compaction, Persistent Sessions, Async Memory, and OpenTelemetry Tracing:

    study_coach_coordinator (LlmAgent, PRO tier)
      ├── Tools: get_learner_mastery_diagnostics, schedule_spaced_repetition_review,
      │          record_quiz_attempt_and_score, reset_learner_mastery_history (HITL),
      │          PreloadMemoryTool
      └── Sub-Agent: adaptive_study_pipeline (SequentialAgent)
            ├── 1. diagnostic_and_research_stage (ParallelAgent)
            │     ├── curriculum_research_agent (FLASH tier) -> state["concept_notes"]
            │     └── mastery_diagnostic_agent  (FLASH tier) -> state["diagnostic_plan"]
            ├── 2. quiz_refinement_loop (LoopAgent, max_iterations=3)
            │     ├── quiz_author_agent         (PRO tier)   -> state["practice_quiz"]
            │     └── pedagogy_critic_agent     (PRO tier)   -> self-eval + approve_and_exit_quiz_refinement_loop
            └── 3. study_session_synthesizer    (FLASH tier) -> state["final_study_packet"]
"""

from __future__ import annotations

from typing import Any

from study_coach.config.models import ModelRouter, TaskComplexity
from study_coach.config.secrets import get_secret_client
from study_coach.config.settings import Settings, get_settings
from study_coach.memory.async_memory import (
    AsyncMemoryConsolidator,
    build_after_agent_memory_callback,
    build_memory_service,
)
from study_coach.memory.compaction import build_adk_compaction_config
from study_coach.memory.session_store import build_session_service
from study_coach.observability.logging_config import configure_structured_logging
from study_coach.observability.tracing import configure_tracing
from study_coach.prompts.constitution import (
    COORDINATOR_CONSTITUTION,
    CURRICULUM_RESEARCHER_CONSTITUTION,
    MASTERY_DIAGNOSTIC_CONSTITUTION,
    PEDAGOGY_CRITIC_CONSTITUTION,
    QUIZ_AUTHOR_CONSTITUTION,
    SESSION_SYNTHESIZER_CONSTITUTION,
)
from study_coach.security.policy_plugin import AgentOpsSafetyPlugin
from study_coach.tools.study_tools import (
    approve_and_exit_quiz_refinement_loop,
    get_learner_mastery_diagnostics,
    record_quiz_attempt_and_score,
    reset_learner_mastery_history,
    retrieve_curriculum_study_notes,
    schedule_spaced_repetition_review,
)


def build_study_coach_system(
    settings: Settings | None = None,
    *,
    include_mcp: bool = False,
) -> tuple[Any, Any, AsyncMemoryConsolidator]:
    """Build the full multi-agent ADK `root_agent`, `App` (with compaction), and async consolidator."""
    from google.adk.agents import Agent, LoopAgent, ParallelAgent, SequentialAgent
    from google.adk.apps.app import App
    from google.adk.tools import FunctionTool
    from google.adk.tools.preload_memory_tool import PreloadMemoryTool

    cfg = settings or get_settings()
    configure_structured_logging(cfg.log_level)
    configure_tracing(cfg)
    get_secret_client().inject_runtime_credentials()

    router = ModelRouter(cfg)
    safety = AgentOpsSafetyPlugin(cfg)
    memory_service = build_memory_service(cfg)
    consolidator = AsyncMemoryConsolidator(memory_service=memory_service)
    after_agent_cb = build_after_agent_memory_callback(consolidator)

    pro_model = router.build_adk_model(TaskComplexity.PLANNING_AND_CRITIQUE)
    flash_model = router.build_adk_model(TaskComplexity.FAST_EXECUTION)

    # 1. Parallel Stage: Curriculum Research + Mastery Diagnostics (FLASH tier for fast execution)
    research_tools: list[Any] = [FunctionTool(retrieve_curriculum_study_notes)]
    if include_mcp:
        from study_coach.tools.mcp_toolset import build_study_kb_mcp_toolset

        research_tools.append(build_study_kb_mcp_toolset())

    curriculum_research_agent = Agent(
        name="curriculum_research_agent",
        model=flash_model,
        description="Retrieves verified curriculum concepts and common misconceptions.",
        instruction=CURRICULUM_RESEARCHER_CONSTITUTION,
        tools=research_tools,
        output_key="concept_notes",
        before_model_callback=safety.before_model_callback,
        after_model_callback=safety.after_model_callback,
        before_tool_callback=safety.before_tool_callback,
        after_tool_callback=safety.after_tool_callback,
    )

    mastery_diagnostic_agent = Agent(
        name="mastery_diagnostic_agent",
        model=flash_model,
        description="Inspects persistent learner mastery history to calibrate difficulty.",
        instruction=MASTERY_DIAGNOSTIC_CONSTITUTION,
        tools=[FunctionTool(get_learner_mastery_diagnostics)],
        output_key="diagnostic_plan",
        before_model_callback=safety.before_model_callback,
        after_model_callback=safety.after_model_callback,
        before_tool_callback=safety.before_tool_callback,
        after_tool_callback=safety.after_tool_callback,
    )

    diagnostic_and_research_stage = ParallelAgent(
        name="diagnostic_and_research_stage",
        description="Runs curriculum retrieval and mastery diagnostics concurrently.",
        sub_agents=[curriculum_research_agent, mastery_diagnostic_agent],
    )

    # 2. Iterative Self-Eval Refinement Loop (PRO tier for high-precision authoring & critique)
    quiz_author_agent = Agent(
        name="quiz_author_agent",
        model=pro_model,
        description="Drafts and refines a calibrated 3-question active-recall quiz.",
        instruction=QUIZ_AUTHOR_CONSTITUTION,
        output_key="practice_quiz",
        before_model_callback=safety.before_model_callback,
        after_model_callback=safety.after_model_callback,
    )

    pedagogy_critic_agent = Agent(
        name="pedagogy_critic_agent",
        model=pro_model,
        description="Self-evaluation guardrail checking factual grounding, difficulty, and safety.",
        instruction=PEDAGOGY_CRITIC_CONSTITUTION,
        tools=[FunctionTool(approve_and_exit_quiz_refinement_loop)],
        output_key="critique_feedback",
        before_model_callback=safety.before_model_callback,
        after_model_callback=safety.after_model_callback,
        before_tool_callback=safety.before_tool_callback,
        after_tool_callback=safety.after_tool_callback,
    )

    quiz_refinement_loop = LoopAgent(
        name="quiz_refinement_loop",
        description="Iteratively refines the adaptive quiz until pedagogy_critic_agent approves.",
        sub_agents=[quiz_author_agent, pedagogy_critic_agent],
        max_iterations=3,
    )

    # 3. Synthesis Stage (FLASH tier)
    study_session_synthesizer = Agent(
        name="study_session_synthesizer",
        model=flash_model,
        description="Synthesizes notes, mastery diagnostics, and verified quiz into a study packet.",
        instruction=SESSION_SYNTHESIZER_CONSTITUTION,
        output_key="final_study_packet",
        before_model_callback=safety.before_model_callback,
        after_model_callback=safety.after_model_callback,
        after_agent_callback=after_agent_cb,
    )

    adaptive_study_pipeline = SequentialAgent(
        name="adaptive_study_pipeline",
        description=(
            "Full multi-agent study workflow: parallel research & diagnostics -> "
            "self-evaluated quiz refinement loop -> final study packet synthesis."
        ),
        sub_agents=[
            diagnostic_and_research_stage,
            quiz_refinement_loop,
            study_session_synthesizer,
        ],
    )

    # 4. Root Coordinator (PRO tier) with persistent memory preload + HITL-guarded tools
    coordinator = Agent(
        name="study_coach_coordinator",
        model=pro_model,
        description="Personal Study Coach & Adaptive Quiz Tutor coordinator.",
        instruction=COORDINATOR_CONSTITUTION,
        tools=[
            PreloadMemoryTool(),
            FunctionTool(get_learner_mastery_diagnostics),
            FunctionTool(schedule_spaced_repetition_review),
            FunctionTool(record_quiz_attempt_and_score),
            FunctionTool(reset_learner_mastery_history),
        ],
        sub_agents=[adaptive_study_pipeline],
        before_model_callback=safety.before_model_callback,
        after_model_callback=safety.after_model_callback,
        before_tool_callback=safety.before_tool_callback,
        after_tool_callback=safety.after_tool_callback,
        after_agent_callback=after_agent_cb,
    )

    adk_app = App(
        name=cfg.app_name,
        root_agent=coordinator,
        events_compaction_config=build_adk_compaction_config(cfg),
    )
    return coordinator, adk_app, consolidator


def build_runner(settings: Settings | None = None) -> Any:
    """Create a production-configured ADK Runner with persistent SessionService & MemoryService."""
    from google.adk.runners import Runner

    cfg = settings or get_settings()
    _, adk_app, _ = build_study_coach_system(cfg)
    return Runner(
        app=adk_app,
        session_service=build_session_service(cfg),
        memory_service=build_memory_service(cfg),
    )


# Standard ADK module-level exports for `adk web`, `adk run`, and `adk eval`
root_agent: Any = None
app: Any = None
memory_consolidator: AsyncMemoryConsolidator | None = None
try:
    root_agent, app, memory_consolidator = build_study_coach_system()
except ImportError:  # Allows importing submodules in minimal environments without google-adk
    pass

# Study Coach Agent — Technical & Behavioral Specification

## 1. Problem & Objective
Learners studying technical subjects struggle to identify their true knowledge gaps, review concepts at optimal spaced-repetition intervals, and practice with calibrated, self-checked quizzes. **Study Coach Agent** (*Agents for Good*) solves this with an adaptive, multi-agent ADK tutoring system backed by persistent session state, non-blocking long-term memory, and strict AgentOps guardrails.

## 2. Structured Architecture Contract (YAML)

```yaml
agent_system:
  name: study_coach_agent
  framework: google-adk-python
  track: agents_for_good
  orchestration:
    root: study_coach_coordinator
    pipeline:
      type: SequentialAgent
      stages:
        - name: diagnostic_and_research_stage
          type: ParallelAgent
          sub_agents:
            - curriculum_research_agent
            - mastery_diagnostic_agent
        - name: quiz_refinement_loop
          type: LoopAgent
          max_iterations: 3
          sub_agents:
            - quiz_author_agent
            - pedagogy_critic_agent
        - name: study_session_synthesizer
          type: LlmAgent
  model_routing:
    planning_and_critique: MODEL_PRO
    retrieval_and_synthesis: MODEL_FLASH
    guardrails_and_compaction: MODEL_FLASH_LITE
  safety:
    hitl_required_tools:
      - reset_learner_mastery_history
    pii_redaction_surfaces:
      - structured_logs
      - async_memory_consolidation
      - model_outputs
```

## 3. Acceptance Criteria (BDD / Gherkin)

```gherkin
Feature: Adaptive Study Session Generation
  Scenario: Learner requests a study session on a curriculum topic
    Given a learner with prior mastery records stored in the persistent database
    When the learner asks "Help me study binary search trees and quiz me"
    Then the parallel stage retrieves curriculum notes via MCP and diagnoses mastery gaps
    And the quiz_refinement_loop generates a calibrated quiz verified by pedagogy_critic_agent
    And the final study packet includes explanations, targeted practice questions, and next review date

  Scenario: Guided error recovery on invalid tool input
    Given an agent invokes schedule_spaced_repetition_review with an out-of-range quality score of 9
    When Pydantic schema validation fails
    Then the tool returns a structured ToolErrorResponse with actionable recovery_instructions
    And does not raise an unhandled exception

  Scenario: Human-in-the-Loop gate on destructive mastery reset
    Given a learner or prompt requests reset_learner_mastery_history
    When before_tool_callback intercepts the tool call without human approval
    Then AgentOpsSafetyPlugin halts execution and requests explicit human confirmation
    And logs both the intended action and the blocked outcome with PII scrubbed
```

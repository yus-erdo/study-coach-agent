---
name: study-coach-eval
description: Use when authoring or evaluating Study Coach Agent drills, updating golden eval cases, or auditing tool trajectories. Do NOT use for general infrastructure or Terraform edits.
---

# Study Coach Evaluation & Drill Authoring Skill

## When to Use
- Adding new synthetic curriculum topics or quiz drills to `mcp_server/study_kb_server.py`.
- Updating golden regression cases in `tests/evals/study_coach.evalset.json` or `tests/evals/golden_cases.test.json`.
- Auditing `pedagogy_critic_agent` self-evaluation rubrics.

## Mandatory Rules (and Why)
1. **Use only synthetic data:** Never include real student PII, real emails, or proprietary textbook excerpts so the public repository stays safe and compliant.
2. **Validate both output and trajectory:** Every golden eval case MUST assert expected tool calls (`tool_trajectory`) as well as final response quality, because a fluent answer that skipped `retrieve_curriculum_study_notes` or `get_learner_mastery_diagnostics` is a silent grounding failure.
3. **Run the deterministic suite first:** Execute `pytest tests/unit tests/evals` before proposing any prompt or tool-schema change.

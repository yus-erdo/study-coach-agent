"""Persistent Session State & Curriculum Knowledge Store.

1. Session Service Factory: Uses ADK `DatabaseSessionService` backed by persistent SQLite
   (or Cloud SQL/Postgres via `SESSION_DB_URL`), or `VertexAiSessionService` in Vertex AI.
2. Persistent Study Knowledge Repository: Stores curriculum notes, spaced-repetition SM-2
   mastery records, and quiz history in SQLite with token-overlap relevance scoring.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from study_coach.config.settings import Settings, get_settings
from study_coach.memory.db_init import init_knowledge_db


def build_session_service(settings: Settings | None = None) -> Any:
    """Create a persistent ADK SessionService (DatabaseSessionService or VertexAiSessionService)."""
    cfg = settings or get_settings()
    if cfg.memory_backend == "vertex_memory_bank" and cfg.vertex_agent_engine_id:
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=cfg.google_cloud_project,
            location=cfg.google_cloud_location,
            agent_engine_id=cfg.vertex_agent_engine_id,
        )

    from google.adk.sessions import DatabaseSessionService

    db_url = cfg.session_db_url
    if db_url.startswith("sqlite"):
        db_file = db_url.split("///")[-1]
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)
    return DatabaseSessionService(db_url=db_url)


class PersistentStudyRepository:
    """Persistent SQLite repository for curriculum notes, learner mastery, and quiz attempts."""

    def __init__(self, db_path: str | None = None) -> None:
        self._db_path = db_path or get_settings().knowledge_db_path
        conn = init_knowledge_db(self._db_path)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quiz_attempts (
                attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                learner_id TEXT NOT NULL,
                topic_id TEXT NOT NULL,
                correct_answers INTEGER NOT NULL,
                total_questions INTEGER NOT NULL,
                accuracy_ratio REAL NOT NULL,
                missed_concepts_json TEXT NOT NULL,
                created_at_iso TEXT NOT NULL
            )
            """
        )
        conn.commit()
        conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def list_valid_topic_ids(self) -> list[str]:
        """Return all valid curriculum topic IDs stored in the persistent database."""
        with self._connect() as conn:
            rows = conn.execute("SELECT topic_id FROM curriculum_topics ORDER BY topic_id").fetchall()
            return [str(r["topic_id"]) for r in rows]

    def search_study_notes(self, query: str, max_results: int = 3) -> list[dict[str, str]]:
        """Retrieve matching curriculum notes ranked by lexical + cosine token similarity."""
        query_tokens = self._tokenize(query)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT topic_id, title, subject, summary, common_misconception FROM curriculum_topics"
            ).fetchall()

        scored: list[tuple[float, dict[str, str]]] = []
        q_lower = query.lower()
        for row in rows:
            record = {k: str(row[k]) for k in row.keys()}
            blob = f"{record['topic_id']} {record['title']} {record['subject']} {record['summary']}"
            score = self._cosine_similarity(query_tokens, self._tokenize(blob))
            if q_lower in blob.lower():
                score += 0.5
            if score > 0.0:
                scored.append((score, record))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:max_results]]

    def get_learner_mastery(
        self, learner_id: str, topic_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Fetch persistent spaced-repetition mastery snapshots for a learner."""
        with self._connect() as conn:
            if topic_id:
                rows = conn.execute(
                    """
                    SELECT
                        t.topic_id, t.title,
                        COALESCE(m.mastery_score, 0.0) AS mastery_score,
                        COALESCE(m.easiness_factor, 2.5) AS easiness_factor,
                        COALESCE(m.interval_days, 0) AS interval_days,
                        COALESCE(m.repetitions, 0) AS repetitions,
                        m.next_review_iso
                    FROM curriculum_topics t
                    LEFT JOIN learner_mastery m
                        ON t.topic_id = m.topic_id AND m.learner_id = ?
                    WHERE t.topic_id = ?
                    """,
                    (learner_id, topic_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        t.topic_id, t.title,
                        COALESCE(m.mastery_score, 0.0) AS mastery_score,
                        COALESCE(m.easiness_factor, 2.5) AS easiness_factor,
                        COALESCE(m.interval_days, 0) AS interval_days,
                        COALESCE(m.repetitions, 0) AS repetitions,
                        m.next_review_iso
                    FROM curriculum_topics t
                    LEFT JOIN learner_mastery m
                        ON t.topic_id = m.topic_id AND m.learner_id = ?
                    ORDER BY mastery_score ASC, t.topic_id ASC
                    """,
                    (learner_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_sm2_schedule(
        self, learner_id: str, topic_id: str, recall_quality: int
    ) -> dict[str, Any]:
        """Apply the SM-2 spaced repetition algorithm and persist the updated schedule."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT easiness_factor, interval_days, repetitions, mastery_score
                FROM learner_mastery
                WHERE learner_id = ? AND topic_id = ?
                """,
                (learner_id, topic_id),
            ).fetchone()

            ef = float(row["easiness_factor"]) if row else 2.5
            interval = int(row["interval_days"]) if row else 0
            reps = int(row["repetitions"]) if row else 0

            if recall_quality < 3:
                reps = 0
                interval = 1
            else:
                reps += 1
                if reps == 1:
                    interval = 1
                elif reps == 2:
                    interval = 6
                else:
                    interval = max(1, round(interval * ef))

            ef = max(
                1.3,
                ef + (0.1 - (5 - recall_quality) * (0.08 + (5 - recall_quality) * 0.02)),
            )
            mastery = round(min(1.0, max(0.0, (recall_quality / 5.0) * 0.7 + min(reps, 5) * 0.06)), 3)
            now = datetime.now(timezone.utc)
            next_review = (now + timedelta(days=interval)).date().isoformat()

            conn.execute(
                """
                INSERT INTO learner_mastery
                    (learner_id, topic_id, easiness_factor, interval_days, repetitions,
                     mastery_score, last_reviewed_iso, next_review_iso)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learner_id, topic_id) DO UPDATE SET
                    easiness_factor = excluded.easiness_factor,
                    interval_days = excluded.interval_days,
                    repetitions = excluded.repetitions,
                    mastery_score = excluded.mastery_score,
                    last_reviewed_iso = excluded.last_reviewed_iso,
                    next_review_iso = excluded.next_review_iso
                """,
                (
                    learner_id,
                    topic_id,
                    round(ef, 3),
                    interval,
                    reps,
                    mastery,
                    now.isoformat(),
                    next_review,
                ),
            )
            conn.commit()

        return {
            "new_easiness_factor": round(ef, 3),
            "next_interval_days": interval,
            "repetitions": reps,
            "updated_mastery_score": mastery,
            "next_review_iso": next_review,
        }

    def record_quiz_attempt(
        self,
        *,
        learner_id: str,
        topic_id: str,
        correct_answers: int,
        total_questions: int,
        missed_concepts_json: str,
    ) -> None:
        """Persist a quiz attempt record in SQLite."""
        accuracy = round(correct_answers / total_questions, 3)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO quiz_attempts
                    (learner_id, topic_id, correct_answers, total_questions,
                     accuracy_ratio, missed_concepts_json, created_at_iso)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    learner_id,
                    topic_id,
                    correct_answers,
                    total_questions,
                    accuracy,
                    missed_concepts_json,
                    now_iso,
                ),
            )
            conn.commit()

    def reset_learner_history(self, learner_id: str) -> int:
        """Delete all mastery and quiz attempt rows for a learner; returns deleted row count."""
        with self._connect() as conn:
            c1 = conn.execute("DELETE FROM learner_mastery WHERE learner_id = ?", (learner_id,)).rowcount
            c2 = conn.execute("DELETE FROM quiz_attempts WHERE learner_id = ?", (learner_id,)).rowcount
            conn.commit()
        return int(c1 + c2)

    @staticmethod
    def _tokenize(text: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for token in text.lower().replace("-", " ").split():
            cleaned = "".join(ch for ch in token if ch.isalnum())
            if len(cleaned) >= 2:
                counts[cleaned] = counts.get(cleaned, 0) + 1
        return counts

    @staticmethod
    def _cosine_similarity(a: dict[str, int], b: dict[str, int]) -> float:
        if not a or not b:
            return 0.0
        dot = sum(val * b.get(tok, 0) for tok, val in a.items())
        norm_a = math.sqrt(sum(v * v for v in a.values()))
        norm_b = math.sqrt(sum(v * v for v in b.values()))
        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

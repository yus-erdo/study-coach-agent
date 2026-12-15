"""Shared SQLite schema & synthetic seed initializer (zero third-party dependencies)."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = os.getenv("KNOWLEDGE_DB_PATH", "./data/study_kb.db")

SEED_TOPICS = [
    (
        "cs-bst",
        "Binary Search Trees",
        "Computer Science",
        "A Binary Search Tree (BST) maintains the invariant: left subtree keys < node key < right subtree keys. "
        "Average search/insert/delete is O(log n); worst-case skewed tree degrades to O(n). "
        "Self-balancing variants (AVL, Red-Black trees) enforce O(log n) height.",
        "Common misconception: forgetting that the BST invariant applies to the ENTIRE subtree, not only immediate children.",
    ),
    (
        "cs-dp",
        "Dynamic Programming",
        "Computer Science",
        "Dynamic Programming solves problems with optimal substructure and overlapping subproblems via "
        "memoization (top-down) or tabulation (bottom-up). Define state, transition recurrence, and base cases explicitly.",
        "Common misconception: applying greedy choices when subproblems interact and require full state tracking.",
    ),
    (
        "ml-bias-variance",
        "Bias-Variance Tradeoff",
        "Machine Learning",
        "Expected generalization error decomposes into Bias^2 + Variance + Irreducible Noise. "
        "High bias causes underfitting (model too simple); high variance causes overfitting (model memorizes noise). "
        "Regularization, cross-validation, and ensembling manage the tradeoff.",
        "Common misconception: assuming more training data alone fixes high bias (underfitting requires higher model capacity or better features).",
    ),
    (
        "sys-cap",
        "CAP Theorem",
        "Distributed Systems",
        "In the presence of a network Partition (P), a distributed data store must choose between "
        "Consistency (C: every read receives the most recent write) and Availability (A: every request receives a non-error response).",
        "Common misconception: thinking you can pick 'CA' in a real distributed network where partitions inevitably occur.",
    ),
]


def init_knowledge_db(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Initialize the persistent SQLite knowledge base and seed synthetic curriculum topics."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS curriculum_topics (
            topic_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            subject TEXT NOT NULL,
            summary TEXT NOT NULL,
            common_misconception TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS study_flashcards (
            card_id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic_id TEXT NOT NULL,
            front_question TEXT NOT NULL,
            back_answer TEXT NOT NULL,
            difficulty TEXT NOT NULL DEFAULT 'medium',
            UNIQUE(topic_id, front_question)
        );

        CREATE TABLE IF NOT EXISTS learner_mastery (
            learner_id TEXT NOT NULL,
            topic_id TEXT NOT NULL,
            easiness_factor REAL NOT NULL DEFAULT 2.5,
            interval_days INTEGER NOT NULL DEFAULT 1,
            repetitions INTEGER NOT NULL DEFAULT 0,
            mastery_score REAL NOT NULL DEFAULT 0.0,
            last_reviewed_iso TEXT,
            next_review_iso TEXT,
            PRIMARY KEY (learner_id, topic_id)
        );
        """
    )
    conn.executemany(
        """
        INSERT OR IGNORE INTO curriculum_topics
            (topic_id, title, subject, summary, common_misconception)
        VALUES (?, ?, ?, ?, ?)
        """,
        SEED_TOPICS,
    )
    conn.commit()
    return conn

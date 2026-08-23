"""SQLite schema definition and migration engine for handoff."""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List


class MigrationError(Exception):
    """Raised when a migration cannot be applied or database schema is incompatible."""


_MIGRATIONS: List[Dict[str, Any]] = [
    {
        "version": 1,
        "name": "0001_initial",
        "statements": [
            """
            CREATE TABLE workspaces (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                retention_policy TEXT NOT NULL DEFAULT 'none'
            );
            """,
            """
            CREATE TABLE sources (
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                raw_text TEXT,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
            );
            """,
            """
            CREATE TABLE runs (
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                source_id TEXT,
                target TEXT NOT NULL,
                budget INTEGER NOT NULL,
                status TEXT NOT NULL,
                model_name TEXT,
                duration_ms INTEGER,
                created_at INTEGER NOT NULL,
                warnings_json TEXT,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE,
                FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE SET NULL
            );
            """,
            """
            CREATE TABLE capsules (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                title TEXT,
                goal TEXT,
                markdown_text TEXT NOT NULL,
                savings_tokens INTEGER,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
            );
            """,
            """
            CREATE TABLE evidence_edges (
                id TEXT PRIMARY KEY,
                capsule_id TEXT NOT NULL,
                fact_kind TEXT NOT NULL,
                edge_hash TEXT NOT NULL,
                excerpt_text TEXT,
                confidence REAL,
                chunk_index INTEGER,
                FOREIGN KEY (capsule_id) REFERENCES capsules(id) ON DELETE CASCADE
            );
            """,
            """
            CREATE INDEX idx_sources_workspace ON sources(workspace_id);
            """,
            """
            CREATE INDEX idx_runs_workspace ON runs(workspace_id);
            """,
            """
            CREATE INDEX idx_capsules_workspace ON capsules(workspace_id);
            """,
            """
            CREATE INDEX idx_evidence_capsule ON evidence_edges(capsule_id);
            """,
        ],
    }
]

LATEST_VERSION = _MIGRATIONS[-1]["version"] if _MIGRATIONS else 0


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS _schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at INTEGER NOT NULL
        );
        """
    )


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    cursor = conn.execute("SELECT version FROM _schema_migrations")
    return {row[0] for row in cursor.fetchall()}


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply all pending migrations inside a transaction.

    Raises MigrationError if the database schema is newer than the code.
    """
    _ensure_migrations_table(conn)
    applied = _applied_versions(conn)
    current_max = max(applied) if applied else 0

    if current_max > LATEST_VERSION:
        raise MigrationError(
            f"Database schema version {current_max} is newer than latest supported version {LATEST_VERSION}"
        )

    to_apply = [m for m in _MIGRATIONS if m["version"] > current_max]
    if not to_apply:
        return

    with conn:
        for migration in to_apply:
            version = migration["version"]
            name = migration["name"]
            for stmt in migration["statements"]:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO _schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, int(time.time())),
            )

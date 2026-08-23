"""Persistent, recoverable job queue with dead worker lease reclamation."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class QueueJob:
    id: str
    workspace_id: str
    task_type: str
    payload: Dict[str, Any]
    status: str
    attempts: int
    max_attempts: int
    created_at: int
    locked_at: Optional[int]
    locked_by: Optional[str]
    error_message: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class JobQueue:
    """SQLite-backed persistent queue with lease timeouts and atomic transitions."""

    def __init__(self, db_path: str | Path = ":memory:"):
        self._db_path = str(db_path)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    created_at INTEGER NOT NULL,
                    locked_at INTEGER,
                    locked_by TEXT,
                    error_message TEXT
                )
                """
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_workspace ON jobs (workspace_id)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs (status, workspace_id)")
            self._conn.commit()

    def enqueue(
        self,
        workspace_id: str,
        task_type: str,
        payload: Dict[str, Any],
        max_attempts: int = 3,
    ) -> QueueJob:
        job_id = str(uuid.uuid4())
        now = time.time_ns()
        job = QueueJob(
            id=job_id,
            workspace_id=workspace_id,
            task_type=task_type,
            payload=payload,
            status="queued",
            attempts=0,
            max_attempts=max_attempts,
            created_at=now,
            locked_at=None,
            locked_by=None,
            error_message=None,
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (id, workspace_id, task_type, payload, status, attempts, max_attempts, created_at, locked_at, locked_by, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.id,
                    job.workspace_id,
                    job.task_type,
                    json.dumps(job.payload),
                    job.status,
                    job.attempts,
                    job.max_attempts,
                    job.created_at,
                    job.locked_at,
                    job.locked_by,
                    job.error_message,
                ),
            )
            self._conn.commit()
        return job

    def dequeue(self, worker_id: str, lease_timeout_sec: float = 60.0) -> Optional[QueueJob]:
        now = time.time()
        stale_threshold = now - lease_timeout_sec

        with self._lock:
            # 1. Look for queued job or reclaimable running job
            row = self._conn.execute(
                """
                SELECT id FROM jobs
                WHERE status = 'queued'
                   OR (status = 'running' AND locked_at <= ?)
                ORDER BY created_at ASC, id ASC
                LIMIT 1
                """,
                (stale_threshold,),
            ).fetchone()

            if row is None:
                return None

            job_id = row["id"]
            # Claim atomically
            cursor = self._conn.execute(
                """
                UPDATE jobs
                SET status = 'running',
                    locked_at = ?,
                    locked_by = ?
                WHERE id = ?
                  AND (status = 'queued' OR (status = 'running' AND locked_at <= ?))
                """,
                (now, worker_id, job_id, stale_threshold),
            )
            self._conn.commit()

            if cursor.rowcount == 0:
                return None

            return self.get_job(job_id)

    def heartbeat(self, job_id: str, worker_id: str) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                """
                UPDATE jobs
                SET locked_at = ?
                WHERE id = ? AND locked_by = ? AND status = 'running'
                """,
                (now, job_id, worker_id),
            )
            self._conn.commit()

    def complete(self, job_id: str, worker_id: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE jobs
                SET status = 'completed', locked_by = NULL, locked_at = NULL
                WHERE id = ? AND locked_by = ?
                """,
                (job_id, worker_id),
            )
            self._conn.commit()

    def fail(
        self,
        job_id: str,
        worker_id: str,
        error_message: str,
        retry: bool = True,
    ) -> None:
        with self._lock:
            row = self._conn.execute("SELECT attempts, max_attempts FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return
            new_attempts = row["attempts"] + 1
            if retry and new_attempts < row["max_attempts"]:
                new_status = "queued"
            else:
                new_status = "failed"

            self._conn.execute(
                """
                UPDATE jobs
                SET status = ?,
                    attempts = ?,
                    error_message = ?,
                    locked_by = NULL,
                    locked_at = NULL
                WHERE id = ?
                """,
                (new_status, new_attempts, error_message, job_id),
            )
            self._conn.commit()

    def cancel(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE jobs
                SET status = 'cancelled', locked_by = NULL, locked_at = NULL
                WHERE id = ?
                """,
                (job_id,),
            )
            self._conn.commit()

    def get_job(self, job_id: str) -> Optional[QueueJob]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_job(row) if row is not None else None

    def list_jobs(
        self,
        workspace_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[QueueJob]:
        conditions = []
        params: List[Any] = []
        if workspace_id is not None:
            conditions.append("workspace_id = ?")
            params.append(workspace_id)
        if status is not None:
            conditions.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM jobs {where} ORDER BY created_at ASC, id ASC", params
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def _row_to_job(self, row: sqlite3.Row) -> QueueJob:
        return QueueJob(
            id=row["id"],
            workspace_id=row["workspace_id"],
            task_type=row["task_type"],
            payload=json.loads(row["payload"]),
            status=row["status"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            created_at=row["created_at"],
            locked_at=row["locked_at"],
            locked_by=row["locked_by"],
            error_message=row["error_message"],
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

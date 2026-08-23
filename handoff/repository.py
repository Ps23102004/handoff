"""High-level repository layer over handoff.store.Database."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, List, Optional, Set

from handoff.store import Database


class Repository:
    """Unified repository managing persistent workspaces, sources, runs, and capsules."""

    def __init__(self, db: Optional[Database] = None):
        self.db = db if db is not None else Database()
        self._archived_workspaces: Set[str] = set()
        self._ensure_default_workspace()

    def _ensure_default_workspace(self) -> None:
        row = self.db.fetchone("SELECT id FROM workspaces WHERE id = ?", ("default",))
        if row is None:
            now = int(time.time())
            self.db.execute(
                "INSERT INTO workspaces (id, name, created_at, updated_at, retention_policy) VALUES (?, ?, ?, ?, ?)",
                ("default", "Default Workspace", now, now, "none"),
            )
            self.db.commit()

    # ------------------------------------------------------------------
    # Workspaces
    # ------------------------------------------------------------------
    def create_workspace(
        self,
        name: str,
        retention_policy: str = "none",
        workspace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        wid = workspace_id or str(uuid.uuid4())
        now = int(time.time())
        self.db.execute(
            "INSERT INTO workspaces (id, name, created_at, updated_at, retention_policy) VALUES (?, ?, ?, ?, ?)",
            (wid, name, now, now, retention_policy),
        )
        self.db.commit()
        return {
            "id": wid,
            "name": name,
            "created_at": now,
            "updated_at": now,
            "retention_policy": retention_policy,
            "is_archived": False,
        }

    def get_or_create_workspace(
        self,
        workspace_id: str = "default",
        name: str = "Default",
    ) -> Dict[str, Any]:
        ws = self.get_workspace(workspace_id)
        if ws is not None:
            return ws
        return self.create_workspace(name=name, workspace_id=workspace_id)

    def get_workspace(self, workspace_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT id, name, created_at, updated_at, retention_policy FROM workspaces WHERE id = ?",
            (workspace_id,),
        )
        if row is None:
            return None
        res = dict(row)
        res["is_archived"] = workspace_id in self._archived_workspaces
        return res

    def list_workspaces(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT id, name, created_at, updated_at, retention_policy FROM workspaces ORDER BY created_at ASC"
        )
        result: List[Dict[str, Any]] = []
        for r in rows:
            wid = r["id"]
            is_archived = wid in self._archived_workspaces
            if not include_archived and is_archived:
                continue
            item = dict(r)
            item["is_archived"] = is_archived
            result.append(item)
        return result

    def update_workspace(
        self,
        workspace_id: str,
        name: Optional[str] = None,
        retention_policy: Optional[str] = None,
        is_archived: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        ws = self.get_workspace(workspace_id)
        if ws is None:
            return None
        new_name = name if name is not None else ws["name"]
        new_policy = retention_policy if retention_policy is not None else ws["retention_policy"]
        if is_archived is not None:
            if is_archived:
                self._archived_workspaces.add(workspace_id)
            else:
                self._archived_workspaces.discard(workspace_id)
        now = int(time.time())
        self.db.execute(
            "UPDATE workspaces SET name = ?, retention_policy = ?, updated_at = ? WHERE id = ?",
            (new_name, new_policy, now, workspace_id),
        )
        self.db.commit()
        return self.get_workspace(workspace_id)

    def delete_workspace(self, workspace_id: str) -> bool:
        cursor = self.db.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))
        self.db.commit()
        self._archived_workspaces.discard(workspace_id)
        return cursor.rowcount > 0

    def search_workspaces(self, query: str) -> List[Dict[str, Any]]:
        pattern = f"%{query}%"
        rows = self.db.fetchall(
            """
            SELECT DISTINCT w.id, w.name, w.created_at, w.updated_at, w.retention_policy
            FROM workspaces w
            LEFT JOIN sources s ON s.workspace_id = w.id
            LEFT JOIN capsules c ON c.workspace_id = w.id
            WHERE w.name LIKE ? OR s.name LIKE ? OR c.title LIKE ? OR c.goal LIKE ? OR c.markdown_text LIKE ?
            ORDER BY w.created_at DESC
            """,
            (pattern, pattern, pattern, pattern, pattern),
        )
        res: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["is_archived"] = r["id"] in self._archived_workspaces
            res.append(item)
        return res

    # ------------------------------------------------------------------
    # Sources
    # ------------------------------------------------------------------
    def record_source(
        self,
        workspace_id: str,
        name: str,
        source_type: str,
        source_hash: str,
        raw_text: Optional[str] = None,
        source_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ws = self.get_workspace(workspace_id)
        if ws is None:
            raise KeyError(f"Workspace {workspace_id!r} does not exist")
        sid = source_id or str(uuid.uuid4())
        now = int(time.time())
        persisted_text = raw_text if ws["retention_policy"] == "keep" else None
        self.db.execute(
            "INSERT INTO sources (id, workspace_id, name, source_type, source_hash, created_at, raw_text) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sid, workspace_id, name, source_type, source_hash, now, persisted_text),
        )
        self.db.commit()
        return {
            "id": sid,
            "workspace_id": workspace_id,
            "name": name,
            "source_type": source_type,
            "source_hash": source_hash,
            "created_at": now,
            "raw_text": persisted_text,
        }

    def list_sources(self, workspace_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT id, workspace_id, name, source_type, source_hash, created_at, raw_text "
            "FROM sources WHERE workspace_id = ? ORDER BY created_at DESC",
            (workspace_id,),
        )
        return [dict(r) for r in rows]

    def get_source(self, source_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT id, workspace_id, name, source_type, source_hash, created_at, raw_text "
            "FROM sources WHERE id = ?",
            (source_id,),
        )
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Runs & History
    # ------------------------------------------------------------------
    def record_run(
        self,
        workspace_id: str,
        target: str,
        budget: int,
        status: str,
        source_id: Optional[str] = None,
        model_name: Optional[str] = None,
        duration_ms: Optional[int] = None,
        warnings: Optional[List[str]] = None,
        capsule_text: Optional[str] = None,
        title: Optional[str] = None,
        goal: Optional[str] = None,
        savings_tokens: int = 0,
        edges: Optional[List[Dict[str, Any]]] = None,
        run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        rid = run_id or str(uuid.uuid4())
        now = int(time.time())
        warnings_json = json.dumps(warnings) if warnings is not None else None
        self.db.execute(
            "INSERT INTO runs (id, workspace_id, source_id, target, budget, status, model_name, duration_ms, created_at, warnings_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, workspace_id, source_id, target, budget, status, model_name, duration_ms, now, warnings_json),
        )
        if capsule_text is not None or savings_tokens > 0 or title is not None or goal is not None:
            self.record_capsule(
                run_id=rid,
                workspace_id=workspace_id,
                markdown_text=capsule_text or "",
                title=title,
                goal=goal,
                savings_tokens=savings_tokens,
                edges=edges,
            )
        self.db.commit()
        return {
            "id": rid,
            "workspace_id": workspace_id,
            "source_id": source_id,
            "target": target,
            "budget": budget,
            "status": status,
            "model_name": model_name,
            "duration_ms": duration_ms,
            "created_at": now,
            "warnings_json": warnings_json,
        }

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT id, workspace_id, source_id, target, budget, status, model_name, duration_ms, created_at, warnings_json "
            "FROM runs WHERE id = ?",
            (run_id,),
        )
        return dict(row) if row else None

    def list_runs(self, workspace_id: str, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT id, workspace_id, source_id, target, budget, status, model_name, duration_ms, created_at, warnings_json "
            "FROM runs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (workspace_id, limit, offset),
        )
        return [dict(r) for r in rows]

    def get_workspace_stats(self, workspace_id: str) -> Dict[str, Any]:
        count_row = self.db.fetchone(
            """
            SELECT count(*), coalesce(sum(c.savings_tokens), 0), avg(r.duration_ms)
            FROM runs r
            LEFT JOIN capsules c ON c.run_id = r.id
            WHERE r.workspace_id = ?
            """,
            (workspace_id,),
        )
        total_runs = count_row[0] if count_row else 0
        total_savings = count_row[1] if count_row else 0
        avg_dur = int(count_row[2]) if count_row and count_row[2] is not None else 0

        models_rows = self.db.fetchall(
            "SELECT DISTINCT model_name FROM runs WHERE workspace_id = ? AND model_name IS NOT NULL",
            (workspace_id,),
        )
        models_used = [r[0] for r in models_rows]

        return {
            "total_runs": total_runs,
            "total_savings_tokens": total_savings,
            "avg_duration_ms": avg_dur,
            "models_used": models_used,
        }

    # ------------------------------------------------------------------
    # Capsules
    # ------------------------------------------------------------------
    def record_capsule(
        self,
        run_id: str,
        workspace_id: str,
        markdown_text: str,
        title: Optional[str] = None,
        goal: Optional[str] = None,
        savings_tokens: int = 0,
        edges: Optional[List[Dict[str, Any]]] = None,
        capsule_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ws = self.get_workspace(workspace_id)
        if ws is None:
            raise KeyError(f"Workspace {workspace_id!r} does not exist")
        cid = capsule_id or str(uuid.uuid4())
        now = int(time.time())
        self.db.execute(
            "INSERT INTO capsules (id, run_id, workspace_id, version, title, goal, markdown_text, savings_tokens, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, run_id, workspace_id, 1, title, goal, markdown_text, savings_tokens, now),
        )
        if edges:
            retain_excerpt = ws["retention_policy"] == "keep"
            for edge in edges:
                eid = str(uuid.uuid4())
                excerpt = edge.get("excerpt_text") if retain_excerpt else None
                self.db.execute(
                    "INSERT INTO evidence_edges (id, capsule_id, fact_kind, edge_hash, excerpt_text, confidence, chunk_index) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        eid,
                        cid,
                        edge.get("fact_kind", "fact"),
                        edge.get("edge_hash", ""),
                        excerpt,
                        edge.get("confidence", 1.0),
                        edge.get("chunk_index", 0),
                    ),
                )
        self.db.commit()
        return {
            "id": cid,
            "run_id": run_id,
            "workspace_id": workspace_id,
            "version": 1,
            "title": title,
            "goal": goal,
            "markdown_text": markdown_text,
            "savings_tokens": savings_tokens,
            "created_at": now,
        }

    def get_capsule(self, capsule_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT id, run_id, workspace_id, version, title, goal, markdown_text, savings_tokens, created_at "
            "FROM capsules WHERE id = ?",
            (capsule_id,),
        )
        return dict(row) if row else None

    def list_capsules(self, workspace_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT id, run_id, workspace_id, version, title, goal, markdown_text, savings_tokens, created_at "
            "FROM capsules WHERE workspace_id = ? ORDER BY created_at DESC",
            (workspace_id,),
        )
        return [dict(r) for r in rows]

    def get_edges(self, capsule_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT id, capsule_id, fact_kind, edge_hash, excerpt_text, confidence, chunk_index "
            "FROM evidence_edges WHERE capsule_id = ? ORDER BY chunk_index ASC",
            (capsule_id,),
        )
        return [dict(r) for r in rows]

"""Workspace run and capsule history management."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from handoff.repository import Repository
from handoff.store import Database


class HistoryManager:
    """Manages execution runs, timeline history, and workspace statistics."""

    def __init__(self, repository: Optional[Repository] = None, database: Optional[Database] = None) -> None:
        if repository is not None:
            self.repository = repository
            self.database = database or repository.db
        elif database is not None:
            self.database = database
            self.repository = Repository(database)
        else:
            self.database = Database.get_default()
            self.repository = Repository(self.database)

    def record_run(
        self,
        workspace_id: str,
        target: str,
        budget: int,
        status: str,
        model_name: Optional[str] = None,
        duration_ms: Optional[int] = None,
        source_id: Optional[str] = None,
        capsule_text: Optional[str] = None,
        title: Optional[str] = None,
        goal: Optional[str] = None,
        savings_tokens: int = 0,
        edges: Optional[List[Dict[str, Any]]] = None,
        warnings: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        return self.repository.record_run(
            workspace_id=workspace_id,
            target=target,
            budget=budget,
            status=status,
            source_id=source_id,
            model_name=model_name,
            duration_ms=duration_ms,
            warnings=warnings,
            capsule_text=capsule_text,
            title=title,
            goal=goal,
            savings_tokens=savings_tokens,
            edges=edges,
        )

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        return self.repository.get_run(run_id)

    def list_runs(self, workspace_id: str, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        return self.repository.list_runs(workspace_id=workspace_id, limit=limit, offset=offset)

    def get_workspace_stats(self, workspace_id: str) -> Dict[str, Any]:
        return self.repository.get_workspace_stats(workspace_id)

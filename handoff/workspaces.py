"""Workspace management layer for handoff."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from handoff.repository import Repository
from handoff.store import Database


class WorkspaceManager:
    """Manages workspace lifecycle, sources, search, and cascading deletions."""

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

    def create_workspace(self, name: str, retention_policy: str = "none") -> Dict[str, Any]:
        return self.repository.create_workspace(name=name, retention_policy=retention_policy)

    def get_workspace(self, workspace_id: str) -> Optional[Dict[str, Any]]:
        return self.repository.get_workspace(workspace_id)

    def list_workspaces(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        return self.repository.list_workspaces(include_archived=include_archived)

    def update_workspace(
        self,
        workspace_id: str,
        name: Optional[str] = None,
        retention_policy: Optional[str] = None,
        is_archived: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        return self.repository.update_workspace(
            workspace_id=workspace_id,
            name=name,
            retention_policy=retention_policy,
            is_archived=is_archived,
        )

    def delete_workspace(self, workspace_id: str) -> bool:
        return self.repository.delete_workspace(workspace_id)

    def search_workspaces(self, query: str) -> List[Dict[str, Any]]:
        return self.repository.search_workspaces(query)

    def add_source(
        self,
        workspace_id: str,
        name: str,
        source_type: str,
        content: str,
    ) -> Dict[str, Any]:
        source_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        return self.repository.record_source(
            workspace_id=workspace_id,
            name=name,
            source_type=source_type,
            source_hash=source_hash,
            raw_text=content,
        )

    def list_sources(self, workspace_id: str) -> List[Dict[str, Any]]:
        return self.repository.list_sources(workspace_id)

"""Capsule versioning, CAS journaling, undo/redo, and optimistic concurrency."""
from __future__ import annotations

import hashlib
import time
from typing import Any, Dict, List, Optional

from handoff.diff import compute_diff_stats, compute_line_diff


class ConflictError(Exception):
    """Raised when an optimistic CAS write detects a stale base version."""


class CapsuleVersion:
    """An immutable snapshot of a capsule at a specific version point."""

    def __init__(
        self,
        version_number: int,
        content: str,
        title: str = "",
        goal: str = "",
        created_at: Optional[int] = None,
        parent_hash: Optional[str] = None,
        change_note: str = "",
    ) -> None:
        self.version_number = version_number
        self.content = content
        self.title = title
        self.goal = goal
        self.created_at = created_at if created_at is not None else int(time.time())
        self.parent_hash = parent_hash
        self.change_note = change_note

    def hash(self) -> str:
        payload = f"{self.version_number}|{self.title}|{self.goal}|{self.content}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version_number": self.version_number,
            "content": self.content,
            "title": self.title,
            "goal": self.goal,
            "created_at": self.created_at,
            "parent_hash": self.parent_hash,
            "change_note": self.change_note,
            "hash": self.hash(),
        }


class VersionJournal:
    """Manages immutable version history and undo/redo stacks per capsule."""

    def __init__(self) -> None:
        self._versions: Dict[str, List[CapsuleVersion]] = {}
        self._current_idx: Dict[str, int] = {}
        self._redo_stack: Dict[str, List[int]] = {}

    def commit_version(
        self,
        capsule_id: str,
        new_content: str,
        title: Optional[str] = None,
        goal: Optional[str] = None,
        base_version: Optional[int] = None,
        change_note: str = "",
    ) -> CapsuleVersion:
        """Commit a new version with optimistic concurrency check."""
        history = self._versions.get(capsule_id, [])
        current_v = history[-1].version_number if history else 0

        if base_version is not None and base_version != current_v:
            raise ConflictError(
                f"Conflict on capsule {capsule_id!r}: expected base version {base_version}, but current is {current_v}"
            )

        parent_hash = history[-1].hash() if history else None
        prev_title = history[-1].title if history else ""
        prev_goal = history[-1].goal if history else ""

        next_v_num = current_v + 1
        snapshot = CapsuleVersion(
            version_number=next_v_num,
            content=new_content,
            title=title if title is not None else prev_title,
            goal=goal if goal is not None else prev_goal,
            parent_hash=parent_hash,
            change_note=change_note,
        )

        history.append(snapshot)
        self._versions[capsule_id] = history
        self._current_idx[capsule_id] = len(history) - 1
        self._redo_stack[capsule_id] = []  # Invalidate redo stack on new commit

        return snapshot

    def get_version(self, capsule_id: str, version_number: int) -> Optional[CapsuleVersion]:
        for v in self._versions.get(capsule_id, []):
            if v.version_number == version_number:
                return v
        return None

    def list_versions(self, capsule_id: str) -> List[CapsuleVersion]:
        return list(self._versions.get(capsule_id, []))

    def undo(self, capsule_id: str) -> Optional[CapsuleVersion]:
        history = self._versions.get(capsule_id, [])
        if not history:
            return None
        idx = self._current_idx.get(capsule_id, len(history) - 1)
        if idx <= 0:
            return history[0]

        # Push current version number onto redo stack
        self._redo_stack.setdefault(capsule_id, []).append(history[idx].version_number)
        self._current_idx[capsule_id] = idx - 1
        return history[idx - 1]

    def redo(self, capsule_id: str) -> Optional[CapsuleVersion]:
        history = self._versions.get(capsule_id, [])
        if not history:
            return None
        redo_list = self._redo_stack.get(capsule_id, [])
        if not redo_list:
            idx = self._current_idx.get(capsule_id, len(history) - 1)
            return history[idx]

        target_v_num = redo_list.pop()
        for i, v in enumerate(history):
            if v.version_number == target_v_num:
                self._current_idx[capsule_id] = i
                return v

        idx = self._current_idx.get(capsule_id, len(history) - 1)
        return history[idx]

    def compare_versions(self, capsule_id: str, v_old: int, v_new: int) -> Dict[str, Any]:
        old_v = self.get_version(capsule_id, v_old)
        new_v = self.get_version(capsule_id, v_new)
        if old_v is None:
            raise ValueError(f"Version {v_old} not found for capsule {capsule_id!r}")
        if new_v is None:
            raise ValueError(f"Version {v_new} not found for capsule {capsule_id!r}")

        diff = compute_line_diff(old_v.content, new_v.content)
        stats = compute_diff_stats(old_v.content, new_v.content)
        return {
            "capsule_id": capsule_id,
            "old_version": v_old,
            "new_version": v_new,
            "old_title": old_v.title,
            "new_title": new_v.title,
            "old_goal": old_v.goal,
            "new_goal": new_v.goal,
            "stats": stats,
            "line_diff": diff,
        }

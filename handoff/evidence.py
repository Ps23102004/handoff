"""Evidence model and API for capsule synthesis."""
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Dict, List, Optional, Set


class FactKind(str, Enum):
    """Classification of the kind of fact an evidence edge supports."""

    DECISION = "decision"
    CONSTRAINT = "constraint"
    ACTION_ITEM = "action_item"
    SCOPE = "scope"
    DEADLINE = "deadline"
    IDENTITY = "identity"
    CONTEXT = "context"

    def __str__(self) -> str:
        return self.value


VALID_FACT_KINDS: Set[str] = {kind.value for kind in FactKind}


def _hash(*parts: Any) -> str:
    """Return a stable hex digest for the concatenation of parts."""
    joined = "|".join(str(part) for part in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


class EvidenceEdge:
    """A single piece of evidence supporting a capsule."""

    def __init__(
        self,
        capsule_id: str,
        fact_kind: str,
        edge_hash: str,
        excerpt_text: Optional[str] = None,
        confidence: float = 1.0,
        chunk_index: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
        edge_id: Optional[str] = None,
    ) -> None:
        if fact_kind not in VALID_FACT_KINDS:
            raise ValueError(
                f"Unknown fact_kind {fact_kind!r}; expected one of {sorted(VALID_FACT_KINDS)}"
            )
        if not (0.0 <= confidence <= 1.0):
            raise ValueError("confidence must be between 0.0 and 1.0")
        if chunk_index < 0:
            raise ValueError("chunk_index must be non-negative")

        self.edge_id = edge_id or _hash(capsule_id, fact_kind, edge_hash, chunk_index)
        self.capsule_id = capsule_id
        self.fact_kind = fact_kind
        self.edge_hash = edge_hash
        self.excerpt_text = excerpt_text
        self.confidence = float(confidence)
        self.chunk_index = int(chunk_index)
        self.metadata: Dict[str, Any] = dict(metadata or {})

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable representation of the edge."""
        return {
            "edge_id": self.edge_id,
            "capsule_id": self.capsule_id,
            "fact_kind": self.fact_kind,
            "edge_hash": self.edge_hash,
            "excerpt_text": self.excerpt_text,
            "confidence": self.confidence,
            "chunk_index": self.chunk_index,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvidenceEdge":
        """Reconstruct an edge from its dict representation."""
        return cls(
            capsule_id=data["capsule_id"],
            fact_kind=data["fact_kind"],
            edge_hash=data["edge_hash"],
            excerpt_text=data.get("excerpt_text"),
            confidence=data.get("confidence", 1.0),
            chunk_index=data.get("chunk_index", 0),
            metadata=data.get("metadata", {}),
            edge_id=data.get("edge_id"),
        )


class EvidenceGraph:
    """Graph of evidence edges grouped by capsule."""

    def __init__(self) -> None:
        self._edges_by_capsule: Dict[str, List[EvidenceEdge]] = {}
        self._retention: Dict[str, str] = {}

    def set_retention_policy(self, capsule_id: str, policy: str) -> None:
        """Set the retention policy ('none', 'short', 'keep') for a capsule."""
        self._retention[capsule_id] = policy

    def add_edge(
        self,
        capsule_id: str,
        fact_kind: str,
        edge_hash: str,
        excerpt_text: Optional[str] = None,
        confidence: float = 1.0,
        chunk_index: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> EvidenceEdge:
        """Add an evidence edge to the graph."""
        policy = self._retention.get(capsule_id, "keep")
        final_excerpt = None if policy == "none" else excerpt_text

        edge = EvidenceEdge(
            capsule_id=capsule_id,
            fact_kind=fact_kind,
            edge_hash=edge_hash,
            excerpt_text=final_excerpt,
            confidence=confidence,
            chunk_index=chunk_index,
            metadata=metadata,
        )
        self._edges_by_capsule.setdefault(capsule_id, []).append(edge)
        return edge

    def get_edges_for_capsule(
        self,
        capsule_id: str,
        min_confidence: float = 0.0,
        fact_kind: Optional[str] = None,
    ) -> List[EvidenceEdge]:
        """Return all edges for a capsule matching the filters."""
        edges = self._edges_by_capsule.get(capsule_id, [])
        result = []
        for edge in edges:
            if edge.confidence < min_confidence:
                continue
            if fact_kind is not None and edge.fact_kind != fact_kind:
                continue
            result.append(edge)
        return result

    def verify_coverage(
        self,
        capsule_id: str,
        required_kinds: List[str],
    ) -> Dict[str, Any]:
        """Verify presence of required fact kinds for a capsule."""
        for kind in required_kinds:
            if kind not in VALID_FACT_KINDS:
                raise ValueError(f"Unknown fact kind {kind!r}")

        edges = self._edges_by_capsule.get(capsule_id, [])
        edge_counts: Dict[str, int] = {k: 0 for k in required_kinds}
        for edge in edges:
            if edge.fact_kind in edge_counts:
                edge_counts[edge.fact_kind] += 1

        missing = [k for k, count in edge_counts.items() if count == 0]
        present = len(required_kinds) - len(missing)
        pct = round((present / max(1, len(required_kinds))) * 100.0, 2)

        return {
            "coverage_pct": pct,
            "missing_kinds": missing,
            "edge_counts": edge_counts,
        }

    def degrade_excerpts(self, capsule_id: str) -> None:
        """Strip plaintext excerpts from edges while preserving hashes and topology."""
        edges = self._edges_by_capsule.get(capsule_id, [])
        for edge in edges:
            edge.excerpt_text = None

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable representation of the graph."""
        return {
            "capsules": {
                capsule_id: [edge.to_dict() for edge in edges]
                for capsule_id, edges in self._edges_by_capsule.items()
            },
            "retention": dict(self._retention),
        }

    def to_json(self, indent: Optional[int] = 2) -> str:
        """Serialize the graph to a JSON string."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvidenceGraph":
        """Reconstruct a graph from its dict representation."""
        graph = cls()
        for capsule_id, edges in data.get("capsules", {}).items():
            for edge_data in edges:
                edge = EvidenceEdge.from_dict(edge_data)
                graph._edges_by_capsule.setdefault(capsule_id, []).append(edge)
        for capsule_id, policy in data.get("retention", {}).items():
            graph._retention[capsule_id] = policy
        return graph

    @classmethod
    def from_json(cls, text: str) -> "EvidenceGraph":
        """Reconstruct a graph from a JSON string."""
        return cls.from_dict(json.loads(text))

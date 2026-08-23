"""Unit tests for handoff.evidence."""
from __future__ import annotations

import unittest

from handoff.evidence import EvidenceEdge, EvidenceGraph


class EvidenceEdgeTests(unittest.TestCase):
    def test_creation_defaults(self) -> None:
        edge = EvidenceEdge(
            capsule_id="cap1", fact_kind="decision", edge_hash="h1"
        )
        self.assertEqual(edge.capsule_id, "cap1")
        self.assertEqual(edge.fact_kind, "decision")
        self.assertEqual(edge.edge_hash, "h1")
        self.assertIsNone(edge.excerpt_text)
        self.assertEqual(edge.confidence, 1.0)
        self.assertEqual(edge.chunk_index, 0)
        self.assertEqual(edge.metadata, {})
        self.assertIsNotNone(edge.edge_id)

    def test_invalid_fact_kind(self) -> None:
        with self.assertRaises(ValueError):
            EvidenceEdge(capsule_id="c", fact_kind="bogus", edge_hash="h")

    def test_invalid_confidence(self) -> None:
        with self.assertRaises(ValueError):
            EvidenceEdge(capsule_id="c", fact_kind="decision", edge_hash="h", confidence=1.5)

    def test_full_creation(self) -> None:
        edge = EvidenceEdge(
            capsule_id="c",
            fact_kind="deadline",
            edge_hash="h",
            excerpt_text="due Friday",
            confidence=0.9,
            chunk_index=3,
            metadata={"source": "note"},
        )
        self.assertEqual(edge.excerpt_text, "due Friday")
        self.assertEqual(edge.confidence, 0.9)
        self.assertEqual(edge.chunk_index, 3)
        self.assertEqual(edge.metadata, {"source": "note"})

    def test_serialization_roundtrip(self) -> None:
        edge = EvidenceEdge(
            capsule_id="c",
            fact_kind="scope",
            edge_hash="h",
            excerpt_text="text",
            confidence=0.7,
            chunk_index=1,
            metadata={"k": "v"},
        )
        restored = EvidenceEdge.from_dict(edge.to_dict())
        self.assertEqual(restored.to_dict(), edge.to_dict())


class EvidenceGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        self.graph = EvidenceGraph()

    def test_add_and_get_edges(self) -> None:
        self.graph.add_edge(
            "c1", "decision", "h1", excerpt_text="a", confidence=0.9
        )
        self.graph.add_edge(
            "c1", "deadline", "h2", excerpt_text="b", confidence=0.4
        )
        self.graph.add_edge(
            "c2", "scope", "h3", excerpt_text="c", confidence=0.8
        )

        all_edges = self.graph.get_edges_for_capsule("c1")
        self.assertEqual(len(all_edges), 2)

        high_conf = self.graph.get_edges_for_capsule("c1", min_confidence=0.5)
        self.assertEqual(len(high_conf), 1)
        self.assertEqual(high_conf[0].fact_kind, "decision")

        by_kind = self.graph.get_edges_for_capsule("c1", fact_kind="deadline")
        self.assertEqual(len(by_kind), 1)
        self.assertEqual(by_kind[0].fact_kind, "deadline")

    def test_get_edges_for_unknown_capsule(self) -> None:
        self.assertEqual(self.graph.get_edges_for_capsule("nope"), [])

    def test_verify_coverage(self) -> None:
        self.graph.add_edge("c1", "decision", "h1", confidence=0.9)
        self.graph.add_edge("c1", "deadline", "h2", confidence=0.9)
        self.graph.add_edge("c1", "scope", "h3", confidence=0.9)

        result = self.graph.verify_coverage(
            "c1", ["decision", "deadline", "scope"]
        )
        self.assertEqual(result["coverage_pct"], 100.0)
        self.assertEqual(result["missing_kinds"], [])
        self.assertEqual(result["edge_counts"]["decision"], 1)

    def test_verify_coverage_missing(self) -> None:
        self.graph.add_edge("c1", "decision", "h1", confidence=0.9)

        result = self.graph.verify_coverage(
            "c1", ["decision", "deadline", "scope"]
        )
        self.assertEqual(result["coverage_pct"], 33.33)
        self.assertEqual(
            sorted(result["missing_kinds"]), ["deadline", "scope"]
        )

    def test_verify_coverage_invalid_kind(self) -> None:
        with self.assertRaises(ValueError):
            self.graph.verify_coverage("c1", ["bogus"])

    def test_degrade_excerpts_zero_retention(self) -> None:
        self.graph.set_retention_policy("c1", "none")
        self.graph.add_edge(
            "c1", "decision", "hashA", excerpt_text="secret", confidence=0.9
        )
        self.graph.add_edge(
            "c1", "deadline", "hashB", excerpt_text="also secret",
            confidence=0.9,
        )

        self.graph.degrade_excerpts("c1")

        edges = self.graph.get_edges_for_capsule("c1")
        for edge in edges:
            self.assertIsNone(edge.excerpt_text)
            self.assertTrue(edge.edge_hash.startswith("hash"))

        self.assertEqual(len(edges), 2)

    def test_degrade_preserves_topology_and_hashes(self) -> None:
        self.graph.add_edge(
            "c1", "decision", "hashA", excerpt_text="a", confidence=0.9
        )
        before = self.graph.to_dict()
        hashes_before = {e["edge_hash"] for e in before["capsules"]["c1"]}

        self.graph.degrade_excerpts("c1")

        after = self.graph.to_dict()
        hashes_after = {e["edge_hash"] for e in after["capsules"]["c1"]}
        self.assertEqual(hashes_before, hashes_after)
        for edge_data in after["capsules"]["c1"]:
            self.assertIsNone(edge_data["excerpt_text"])

    def test_serialization_roundtrip(self) -> None:
        self.graph.set_retention_policy("c1", "none")
        self.graph.add_edge(
            "c1", "decision", "h1", excerpt_text="a", confidence=0.9,
            chunk_index=2, metadata={"x": 1},
        )
        self.graph.degrade_excerpts("c1")

        json_text = self.graph.to_json()
        restored = EvidenceGraph.from_json(json_text)

        self.assertEqual(restored.to_dict(), self.graph.to_dict())

        edges = restored.get_edges_for_capsule("c1")
        self.assertEqual(len(edges), 1)
        self.assertIsNone(edges[0].excerpt_text)
        self.assertEqual(edges[0].chunk_index, 2)
        self.assertEqual(edges[0].metadata, {"x": 1})

    def test_to_dict_structure(self) -> None:
        self.graph.add_edge("c1", "context", "h1", confidence=1.0)
        data = self.graph.to_dict()
        self.assertIn("capsules", data)
        self.assertIn("retention", data)
        self.assertIn("c1", data["capsules"])


if __name__ == "__main__":
    unittest.main()

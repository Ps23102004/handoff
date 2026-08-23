"""Unit tests for the evaluation harness (handoff.eval)."""
from __future__ import annotations

import json
import unittest

from handoff.eval import (
    EvalMetric,
    check_gate_threshold,
    evaluate_extraction,
    evaluate_provider,
)


class StubProvider:
    """A stub LLM provider returning canned JSON."""

    def __init__(self, responses: list[str]):
        self.responses = responses
        self.calls: list[dict] = []

    def generate(self, model: str, prompt: str, json_mode: bool = False, hint: str = "") -> str:
        self.calls.append({"model": model, "prompt": prompt})
        if self.responses:
            return self.responses.pop(0)
        return "[]"


class TestJSONValidityEvaluation(unittest.TestCase):
    def test_valid_array(self):
        extracted = json.dumps([
            {"kind": "entity", "text": "Paris", "conf": 0.9},
            {"kind": "date", "text": "2024-01-01", "conf": 0.8},
        ])
        metric = evaluate_extraction(
            extracted, [{"kind": "entity", "text": "Paris"}], "Paris is a city on 2024-01-01"
        )
        self.assertTrue(metric.json_valid)
        self.assertEqual(metric.facts_extracted, 2)

    def test_malformed_string(self):
        metric = evaluate_extraction("not json", [], "source")
        self.assertFalse(metric.json_valid)
        self.assertEqual(metric.overall_score, 0.0)

    def test_wrong_schema(self):
        extracted = json.dumps([{"kind": "entity"}])  # missing 'text'
        metric = evaluate_extraction(extracted, [], "source")
        self.assertFalse(metric.json_valid)
        self.assertTrue(len(metric.errors) > 0)


class TestPrecisionRecall(unittest.TestCase):
    def test_perfect_overlap(self):
        reference = [
            {"kind": "entity", "text": "London"},
            {"kind": "date", "text": "2024-01-01"},
        ]
        extracted = json.dumps([
            {"kind": "entity", "text": "London", "conf": 0.9},
            {"kind": "date", "text": "2024-01-01", "conf": 0.9},
        ])
        metric = evaluate_extraction(extracted, reference, "London 2024-01-01")
        self.assertAlmostEqual(metric.precision, 1.0)
        self.assertAlmostEqual(metric.recall, 1.0)

    def test_partial_overlap(self):
        reference = [{"kind": "entity", "text": "London"}]
        extracted = json.dumps([
            {"kind": "entity", "text": "London", "conf": 0.9},
            {"kind": "entity", "text": "Manchester", "conf": 0.9},
        ])
        metric = evaluate_extraction(extracted, reference, "London Manchester")
        self.assertAlmostEqual(metric.precision, 0.5)
        self.assertAlmostEqual(metric.recall, 1.0)


class TestHallucinationDetection(unittest.TestCase):
    def test_hallucination_detected(self):
        source = "The meeting is on Monday."
        extracted = json.dumps([{"kind": "date", "text": "Tuesday", "conf": 0.9}])
        metric = evaluate_extraction(extracted, [], source)
        self.assertGreater(metric.hallucination_count, 0)
        self.assertLess(metric.overall_score, 1.0)

    def test_no_hallucination(self):
        source = "The meeting is on Monday."
        extracted = json.dumps([{"kind": "date", "text": "Monday", "conf": 0.9}])
        metric = evaluate_extraction(extracted, [], source)
        self.assertEqual(metric.hallucination_count, 0)


class TestProviderEvaluation(unittest.TestCase):
    def test_provider_aggregation(self):
        provider = StubProvider([
            json.dumps([{"kind": "entity", "text": "London", "conf": 0.9}]),
            "invalid-json",
        ])
        test_cases = [
            {"source_text": "London", "reference_facts": [{"kind": "entity", "text": "London"}]},
            {"source_text": "Paris", "reference_facts": [{"kind": "entity", "text": "Paris"}]},
        ]
        summary = evaluate_provider(provider, "tiny-model", test_cases)
        self.assertEqual(summary["num_cases"], 2)
        self.assertEqual(summary["num_evaluated"], 2)
        self.assertEqual(summary["failures"], 1)
        self.assertAlmostEqual(summary["failure_rate"], 0.5)
        self.assertEqual(len(provider.calls), 2)


class TestThresholdGating(unittest.TestCase):
    def _make_metric(self, score: float, valid: bool) -> EvalMetric:
        return EvalMetric(
            json_valid=valid,
            facts_extracted=1,
            precision=score,
            recall=score,
            latency_ms=10,
            hallucination_count=0,
            overall_score=score,
        )

    def test_pass(self):
        metric = self._make_metric(score=0.9, valid=True)
        self.assertTrue(check_gate_threshold(metric))
        self.assertTrue(check_gate_threshold(metric, min_score=0.8))

    def test_fail_below_threshold(self):
        metric = self._make_metric(score=0.5, valid=True)
        self.assertFalse(check_gate_threshold(metric))

    def test_fail_invalid_json(self):
        metric = self._make_metric(score=0.9, valid=False)
        self.assertFalse(check_gate_threshold(metric))


if __name__ == "__main__":
    unittest.main()

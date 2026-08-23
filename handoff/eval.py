"""Evaluation harness for Tiny-model evaluation gate."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _tokenize(text: str) -> List[str]:
    """Lowercase-tokenize a string on word boundaries."""
    return re.findall(r"[a-z0-9]+", text.lower())


@dataclass
class EvalMetric:
    """Aggregated evaluation metrics for an extraction run."""

    json_valid: bool
    facts_extracted: int
    precision: float
    recall: float
    latency_ms: int
    hallucination_count: int
    overall_score: float = 0.0
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "json_valid": self.json_valid,
            "facts_extracted": self.facts_extracted,
            "precision": self.precision,
            "recall": self.recall,
            "latency_ms": self.latency_ms,
            "hallucination_count": self.hallucination_count,
            "overall_score": self.overall_score,
            "errors": list(self.errors),
        }


def _validate_schema(parsed: Any) -> bool:
    """Validate that parsed structure is a list of fact objects."""
    if not isinstance(parsed, list):
        return False
    for item in parsed:
        if not isinstance(item, dict):
            return False
        if "kind" not in item or "text" not in item:
            return False
    return True


def evaluate_extraction(
    extracted_json: str,
    reference_facts: List[Dict[str, Any]],
    source_text: str,
) -> EvalMetric:
    """Evaluate extracted facts against reference facts and source text."""
    errors: List[str] = []
    json_valid = False
    parsed: Any = None

    try:
        parsed = json.loads(extracted_json)
        if _validate_schema(parsed):
            json_valid = True
        else:
            errors.append("invalid schema: expected list of dicts with 'kind' and 'text'")
    except Exception as exc:
        errors.append(f"malformed json: {exc}")

    if not json_valid or not isinstance(parsed, list):
        return EvalMetric(
            json_valid=False,
            facts_extracted=0,
            precision=0.0,
            recall=0.0,
            latency_ms=0,
            hallucination_count=0,
            overall_score=0.0,
            errors=errors,
        )

    facts_extracted = len(parsed)
    source_tokens = set(_tokenize(source_text))
    ref_texts = [f.get("text", "") for f in reference_facts]
    ref_tokens = set(_tokenize(" ".join(ref_texts)))

    hallucination_count = 0
    matched = 0

    for fact in parsed:
        fact_text = fact.get("text", "")
        fact_tokens = _tokenize(fact_text)
        if not fact_tokens:
            continue

        # Hallucination check: tokens not in source text
        unsupported = [t for t in fact_tokens if t not in source_tokens]
        if len(unsupported) > len(fact_tokens) * 0.5:
            hallucination_count += 1

        # Overlap with reference
        overlap = [t for t in fact_tokens if t in ref_tokens]
        if overlap:
            matched += 1

    denominator = max(1, facts_extracted)
    precision = matched / denominator
    recall = matched / max(1, len(reference_facts)) if reference_facts else precision

    base = 0.5 * precision + 0.5 * recall
    penalty = min(0.5, 0.1 * hallucination_count)
    overall = max(0.0, min(1.0, base - penalty))

    return EvalMetric(
        json_valid=True,
        facts_extracted=facts_extracted,
        precision=precision,
        recall=recall,
        latency_ms=0,
        hallucination_count=hallucination_count,
        overall_score=overall,
        errors=errors,
    )


def evaluate_provider(
    provider: Any,
    model: str,
    test_cases: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Run batch test cases against an LLM provider and aggregate performance."""
    results: List[EvalMetric] = []
    total_latency_ms = 0
    failures = 0

    for case in test_cases:
        source_text = case.get("source_text", "")
        reference_facts = case.get("reference_facts", [])
        start = time.perf_counter()
        try:
            if hasattr(provider, "generate"):
                try:
                    extracted = provider.generate(
                        model=model,
                        prompt=f"CONVERSATION EXCERPT: {source_text}",
                        json_mode=True,
                        hint="stage:extract",
                    )
                except TypeError:
                    extracted = provider.generate(model=model, source_text=source_text)
            else:
                raise ValueError("provider missing generate method")
        except Exception:
            failures += 1
            total_latency_ms += int((time.perf_counter() - start) * 1000)
            continue

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        total_latency_ms += elapsed_ms
        metric = evaluate_extraction(extracted, reference_facts, source_text)
        metric.latency_ms = elapsed_ms
        if not metric.json_valid:
            failures += 1
        results.append(metric)

    n = max(1, len(results))
    avg_precision = sum(m.precision for m in results) / n
    avg_recall = sum(m.recall for m in results) / n
    avg_score = sum(m.overall_score for m in results) / n
    avg_latency = total_latency_ms // n

    return {
        "model": model,
        "num_cases": len(test_cases),
        "num_evaluated": len(results),
        "failures": failures,
        "failure_rate": failures / len(test_cases) if test_cases else 1.0,
        "avg_precision": avg_precision,
        "avg_recall": avg_recall,
        "avg_score": avg_score,
        "avg_latency_ms": avg_latency,
        "metrics": [m.to_dict() for m in results],
    }


def check_gate_threshold(metric: EvalMetric, min_score: float = 0.7) -> bool:
    """Verify if extraction metrics pass production threshold."""
    return bool(metric.json_valid and metric.overall_score >= min_score)

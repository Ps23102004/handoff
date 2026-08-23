"""Unit tests for model capabilities classification and multi-tier stage routing."""
from __future__ import annotations

import unittest
from unittest import mock

from handoff.router import (
    TIER_EDGE,
    TIER_EMBEDDINGS,
    TIER_LARGE,
    TIER_MEDIUM,
    ModelRouter,
    classify_tier,
)


class TestModelClassification(unittest.TestCase):
    def test_tier_classification(self) -> None:
        self.assertEqual(classify_tier("gemma4:e2b-mlx"), TIER_EDGE)
        self.assertEqual(classify_tier("gemma4:e4b-mlx"), TIER_EDGE)
        self.assertEqual(classify_tier("ornith:1.5-9b-mlx-72k"), TIER_MEDIUM)
        self.assertEqual(classify_tier("gemma4:12b-mlx-72k"), TIER_MEDIUM)
        self.assertEqual(classify_tier("qwen3.8:27b-mlx-72k"), TIER_LARGE)
        self.assertEqual(classify_tier("ornith:1.5-35b-a3b-gguf-72k"), TIER_LARGE)
        self.assertEqual(classify_tier("muse-glimmer:30b-mlx-72k"), TIER_LARGE)
        self.assertEqual(classify_tier("nomic-embed-text:latest"), TIER_EMBEDDINGS)


class TestModelRouter(unittest.TestCase):
    def test_default_balanced_chain(self) -> None:
        router = ModelRouter(profile="balanced")
        synth_chain = router.resolve_chain("synthesize")
        self.assertIn("qwen3.8:27b-mlx-72k", synth_chain)
        self.assertIn("deterministic", synth_chain)

    def test_fast_profile_chain(self) -> None:
        router = ModelRouter(profile="fast")
        extract_chain = router.resolve_chain("extract")
        self.assertEqual(extract_chain[0], "gemma4:e4b-mlx")

    def test_stage_override(self) -> None:
        router = ModelRouter(profile="balanced", stage_overrides={"extract": "custom:model-7b"})
        extract_chain = router.resolve_chain("extract")
        self.assertEqual(extract_chain[0], "custom:model-7b")

    def test_from_env_parsing(self) -> None:
        env = {
            "HANDOFF_PROFILE": "quality",
            "HANDOFF_STAGE": "synthesize=muse-glimmer:30b-mlx-72k, extract=gemma4:12b-mlx",
        }
        with mock.patch.dict("os.environ", env):
            router = ModelRouter.from_env()
            self.assertEqual(router.profile, "quality")
            self.assertEqual(router.stage_overrides["synthesize"], "muse-glimmer:30b-mlx-72k")
            self.assertEqual(router.stage_overrides["extract"], "gemma4:12b-mlx")

    def test_select_model_available_first(self) -> None:
        available = {"ornith:1.5-35b-a3b-gguf-72k"}
        router = ModelRouter(profile="balanced", available_models=available)
        chosen = router.select_model("synthesize")
        self.assertEqual(chosen, "ornith:1.5-35b-a3b-gguf-72k")

    def test_select_model_fallback_to_deterministic(self) -> None:
        available = set()  # No local models installed
        router = ModelRouter(profile="balanced", available_models=available)
        chosen = router.select_model("synthesize")
        self.assertEqual(chosen, "deterministic")

    def test_compute_context_budget(self) -> None:
        router = ModelRouter(profile="balanced")
        # 72k model with 64k default cap
        budget_72k = router.compute_context_budget("qwen3.8:27b-mlx-72k", requested_budget=100000)
        self.assertEqual(budget_72k, 64000)

        # Quality profile allows up to 72k
        router_q = ModelRouter(profile="quality")
        budget_q = router_q.compute_context_budget("qwen3.8:27b-mlx-72k", requested_budget=100000)
        self.assertEqual(budget_q, 72000)

        # Edge model capped at 32k
        budget_edge = router.compute_context_budget("gemma4:e4b-mlx", requested_budget=64000)
        self.assertEqual(budget_edge, 32000)


if __name__ == "__main__":
    unittest.main()

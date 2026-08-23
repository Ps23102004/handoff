"""Model capabilities classification and multi-tier stage router."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Set

TIER_EDGE = "edge"
TIER_MEDIUM = "medium"
TIER_LARGE = "large"
TIER_EMBEDDINGS = "embeddings"

VALID_STAGES = ("filter", "extract", "synthesize", "embed")

# Canonical tier models
_TIER_MODELS: Dict[str, List[str]] = {
    TIER_EDGE: [
        "gemma4:e2b-mlx",
        "gemma4:e4b-mlx",
    ],
    TIER_MEDIUM: [
        "gemma4:12b-mlx-72k",
        "gemma4:12b-mlx",
        "ornith:1.5-9b-mlx-72k",
        "ornith:1.5-9b-mlx",
    ],
    TIER_LARGE: [
        "qwen3.8:27b-mlx-72k",
        "qwen3.8:27b-mlx",
        "ornith:1.5-35b-a3b-gguf-72k",
        "ornith:1.5-35b-a3b-gguf",
        "muse-glimmer:30b-mlx-72k",
    ],
    TIER_EMBEDDINGS: [
        "nomic-embed-text:latest",
    ],
}

_STAGE_PREFS: Dict[str, Dict[str, List[str]]] = {
    "balanced": {
        "filter": ["gemma4:12b-mlx-72k", "gemma4:12b-mlx", "gemma4:e4b-mlx", "deterministic"],
        "extract": ["gemma4:12b-mlx-72k", "gemma4:12b-mlx", "ornith:1.5-9b-mlx-72k", "gemma4:e4b-mlx", "deterministic"],
        "synthesize": ["qwen3.8:27b-mlx-72k", "ornith:1.5-35b-a3b-gguf-72k", "gemma4:12b-mlx-72k", "deterministic"],
        "embed": ["nomic-embed-text:latest", "deterministic"],
    },
    "fast": {
        "filter": ["gemma4:e2b-mlx", "gemma4:e4b-mlx", "deterministic"],
        "extract": ["gemma4:e4b-mlx", "gemma4:e2b-mlx", "deterministic"],
        "synthesize": ["gemma4:12b-mlx-72k", "gemma4:e4b-mlx", "deterministic"],
        "embed": ["nomic-embed-text:latest", "deterministic"],
    },
    "quality": {
        "filter": ["gemma4:12b-mlx-72k", "ornith:1.5-9b-mlx-72k", "deterministic"],
        "extract": ["qwen3.8:27b-mlx-72k", "ornith:1.5-35b-a3b-gguf-72k", "gemma4:12b-mlx-72k", "deterministic"],
        "synthesize": ["qwen3.8:27b-mlx-72k", "ornith:1.5-35b-a3b-gguf-72k", "muse-glimmer:30b-mlx-72k", "deterministic"],
        "embed": ["nomic-embed-text:latest", "deterministic"],
    },
    "offline": {
        "filter": ["deterministic"],
        "extract": ["deterministic"],
        "synthesize": ["deterministic"],
        "embed": ["deterministic"],
    },
}

_PROFILE_CAPS: Dict[str, int] = {
    "balanced": 64000,
    "default": 64000,
    "fast": 32000,
    "quality": 72000,
    "offline": 32000,
    "deterministic": 32000,
}


def classify_tier(name: str) -> str:
    """Classify a model name into a capability tier."""
    lower = name.lower()
    if "embed" in lower:
        return TIER_EMBEDDINGS
    match = re.search(r"(\d+)b", lower)
    if match:
        params = int(match.group(1))
        if params <= 4:
            return TIER_EDGE
        if params <= 12:
            return TIER_MEDIUM
        return TIER_LARGE
    if "e2b" in lower or "e4b" in lower:
        return TIER_EDGE
    return TIER_MEDIUM


class ModelRouter:
    """Multi-tier model routing and context budget manager."""

    def __init__(
        self,
        profile: str = "balanced",
        stage_overrides: Optional[Dict[str, str]] = None,
        available_models: Optional[Set[str]] = None,
    ) -> None:
        self.profile = profile if profile in _STAGE_PREFS else "balanced"
        self.stage_overrides = stage_overrides or {}
        self.available_models = available_models or set()

    @classmethod
    def from_env(cls, profile: Optional[str] = None) -> "ModelRouter":
        p = profile or os.environ.get("HANDOFF_PROFILE", "balanced")
        overrides: Dict[str, str] = {}
        raw = os.environ.get("HANDOFF_STAGE", "")
        for token in raw.split(","):
            token = token.strip()
            if "=" in token:
                s, m = token.split("=", 1)
                s = s.strip().lower()
                m = m.strip()
                if s in VALID_STAGES and m:
                    overrides[s] = m
        return cls(profile=p, stage_overrides=overrides)

    def resolve_chain(self, stage: str) -> List[str]:
        """Return the ordered fallback model chain for a stage."""
        stage = stage.lower()
        if stage not in VALID_STAGES:
            return []

        chain: List[str] = []
        if stage in self.stage_overrides:
            chain.append(self.stage_overrides[stage])

        stage_dict = _STAGE_PREFS.get(self.profile, _STAGE_PREFS["balanced"])
        models = stage_dict.get(stage, [])
        for m in models:
            if m not in chain:
                chain.append(m)

        if "deterministic" not in chain:
            chain.append("deterministic")

        return chain

    def select_model(self, stage: str, available_models: Optional[Set[str]] = None) -> str:
        """Select the best available model for the given stage."""
        chain = self.resolve_chain(stage)
        available = available_models if available_models is not None else self.available_models

        for model in chain:
            if model == "deterministic" or model in available:
                return model

        return "deterministic"

    def compute_context_budget(self, model_name: str, requested_budget: int = 64000) -> int:
        """Calculate context budget respecting model limits and profile caps."""
        tier = classify_tier(model_name)
        if tier == TIER_EDGE:
            model_cap = 32000
        elif "72k" in model_name.lower():
            model_cap = 72000
        elif tier == TIER_EMBEDDINGS:
            model_cap = 8192
        else:
            model_cap = 64000

        profile_cap = _PROFILE_CAPS.get(self.profile, 64000)
        effective = min(requested_budget, model_cap, profile_cap)
        return max(1000, effective)

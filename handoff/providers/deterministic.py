"""Deterministic, offline fallback LLM provider."""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import List, Set

from handoff.providers.base import LLMProvider


class DeterministicProvider(LLMProvider):
    """Deterministic provider that performs no network calls."""

    def __init__(self, provider_name: str = "deterministic") -> None:
        self.provider_name = provider_name

    def embed(self, model: str, texts: List[str]) -> List[List[float]]:
        vectors: List[List[float]] = []
        for text in texts:
            digest = hashlib.blake2b(text.encode("utf-8"), digest_size=32).digest()
            raw = []
            for byte in digest:
                raw.extend(((byte >> 4) / 7.5 - 1.0, (byte & 15) / 7.5 - 1.0))
            norm = math.sqrt(sum(v * v for v in raw)) or 1.0
            vectors.append([v / norm for v in raw])
        return vectors

    def generate(
        self,
        model: str,
        prompt: str,
        *,
        json_mode: bool = False,
        hint: str = "",
    ) -> str:
        stage = hint.removeprefix("stage:")
        if stage == "extract" or json_mode:
            excerpt = _conversation_excerpt(prompt)
            return json.dumps(
                [{"kind": "fact", "text": excerpt[:200], "conf": 0.3}],
                ensure_ascii=False,
            )
        if stage == "synthesize":
            quoted = [
                re.sub(r"^\s*>>\s*", "", line).strip()
                for line in prompt.splitlines()
                if re.match(r"^\s*>>", line)
            ]
            bullets = "\n".join(f"- {line}" for line in quoted[:1])
            if not bullets:
                bullets = "- No structured finding was available."
            return "\n\n".join(
                f"## {heading}\n{bullets}"
                for heading in (
                    "The user",
                    "Goal",
                    "Decisions made",
                    "Constraints & preferences",
                    "Open threads",
                )
            )
        return "Mechanical deterministic fallback."

    def probe_models(self) -> Set[str]:
        return {"deterministic", "deterministic-embed", "deterministic-chat"}


def _conversation_excerpt(prompt: str) -> str:
    marker = "CONVERSATION EXCERPT:"
    text = prompt.split(marker, 1)[1] if marker in prompt else prompt
    return " ".join(text.strip().split()) or "No readable conversation excerpt."

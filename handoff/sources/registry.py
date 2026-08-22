"""Adapter registry — detect() picks a format, parse_conversations() walks it."""
from __future__ import annotations

from handoff.models import Conversation


class Adapter:
    """One input format: a detect function and a parse function."""

    def __init__(self, kind: str, detect_fn, parse_fn):
        self.kind = kind
        self.detect = detect_fn
        self.parse = parse_fn
        self.warnings: list[str] = []


def detect(data: bytes | str) -> str:
    """Return the first matching adapter kind, or raise ValueError."""
    for a in REGISTRY:
        a.warnings = []
        if a.detect(data):
            return a.kind
    raise ValueError("unrecognized input")


def parse_conversations(data: bytes | str, kind: str | None = None) -> list[Conversation]:
    """Parse *data* into Conversation objects. Auto-detects if *kind* is None."""
    if kind is None:
        kind = detect(data)
    for a in REGISTRY:
        if a.kind == kind:
            a.warnings = []
            convs = a.parse(data)
            for c in convs:
                c.source = kind
            return convs
    raise ValueError(f"unknown adapter kind: {kind}")


# Import adapters to register them; order matters (fixture LAST).
from handoff.sources import chatgpt_export  # noqa: E402, F401
from handoff.sources import claude_export  # noqa: E402, F401
from handoff.sources import pasted  # noqa: E402, F401
from handoff.sources import fixture  # noqa: E402, F401

REGISTRY: list[Adapter] = [
    chatgpt_export.ADAPTER,
    claude_export.ADAPTER,
    pasted.ADAPTER,
    fixture.ADAPTER,
]

"""Dataclasses shared across the pipeline. One file so every stage agrees."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

KINDS = ("goal", "decision", "fact", "preference", "constraint", "open_thread")

ROLES = ("user", "assistant", "system")


@dataclass
class Turn:
    role: str  # "user" | "assistant" | "system"
    text: str
    ts: str | None = None  # ISO string as found in the export; never coerced


@dataclass
class Conversation:
    id: str
    title: str
    source: str  # "pasted" | "chatgpt_export" | "claude_export" | "fixture"
    turns: list[Turn] = field(default_factory=list)

    @property
    def approx_tokens(self) -> int:
        return sum(approx_tokens(t.text) for t in self.turns)


@dataclass
class Chunk:
    idx: int
    conv_id: str
    text: str
    approx_tokens: int
    turn_start: int  # index into Conversation.turns of first turn (partially) included
    turn_end: int  # exclusive


@dataclass
class Finding:
    kind: str  # one of KINDS
    text: str
    chunk_idx: int
    ts: str | None = None
    conf: float = 1.0  # deterministic twins emit 1.0; LLM findings may self-rate


@dataclass
class Capsule:
    target: str  # "chatgpt" | "claude" | "gemini" | "generic"
    markdown: str
    approx_tokens_in: int
    approx_tokens_out: int
    model_chain: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    degraded: bool = False
    elapsed_s: float = 0.0

    @property
    def savings_pct(self) -> int:
        if not self.approx_tokens_in:
            return 0
        return round(100 * (1 - self.approx_tokens_out / self.approx_tokens_in))


@dataclass
class RunEvent:
    """Progress/warning line, streamed to CLI stderr and the server's poll API."""

    stage: str  # parsing|selecting|extracting|synthesizing|rendering|done
    msg: str
    kind: str = "status"  # status|warn|model|ram|progress
    at: float = 0.0  # time.time() when emitted; 0 = let the emitter stamp it

    def as_dict(self) -> dict:
        return {"stage": self.stage, "msg": self.msg, "kind": self.kind, "at": self.at}


@runtime_checkable
class LLM(Protocol):
    """The seam between the pipeline and whatever answers prompts.

    Milestone 1 passes a deterministic twin on every call (and --no-llm forces it
    forever); milestone 3 passes engine.ModelRunner. Stages must call ONLY through
    this protocol — no urllib, no Ollama URL, inside select/extract/synthesize.
    """

    def generate(self, model: str, prompt: str, *, json_mode: bool = False,
                 hint: str = "") -> str: ...

    def embed(self, model: str, texts: list[str]) -> list[list[float]]: ...


def approx_tokens(text: str) -> int:
    """Chars/3.6 — honest-enough cross-model average; every number we surface
    says 'approx' because no tokenizer on Earth is authoritative for 'any assistant'."""
    return int(len(text) / 3.6) if text else 0

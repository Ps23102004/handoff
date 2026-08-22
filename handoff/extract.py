"""Stage B: convert one selected chunk into typed findings."""
from __future__ import annotations

import json
import math
import re

from handoff.models import KINDS, Chunk, Finding, LLM

PROMPT_HEADER = """Extract concise findings from the conversation excerpt.
Return only a JSON array, no preamble or commentary. Each item must have kind,
text, and conf. Valid kinds: goal, decision, fact, preference, constraint,
open_thread. Keep each finding to one line.

Authority rules:
- User statements are authoritative for goals, decisions, preferences, scope,
  constraints, approvals, and deadlines.
- An assistant question, suggestion, recommendation, or proposed future phase is
  NOT a decision unless a later user message explicitly approves or adopts it.
- A user's question is not approval. Negated, rejected, and tentative choices
  are not affirmative decisions. Apply polarity and chronology: the latest
  explicit user statement about a choice controls.
- Want, prefer, should, evaluate, discuss, and consider language is not a
  settled decision. Require explicit approve/decide/will/must/keep/use language
  or an unambiguous imperative. Treat "will" as settled only with a concrete
  action such as use/adopt/choose/keep/retain/migrate/ship. Match every specific
  subject token; a shared generic word (such as server) is not enough.
- Later user statements override earlier suggestions. Explicit out-of-scope
  constraints must not be emitted as decisions or goals unless the user later
  explicitly approves that same work or puts it back in scope.
- Out-of-scope declarations must themselves be affirmative and declarative,
  never questions, tentative suggestions, or negated statements.
- Preserve explicit dates, deadlines, quantities, and rollout limits.
- Do not infer a person's, company's, or team's identity from the project topic.
  Only emit identity as a fact when a user explicitly states it."""


class ExtractError(ValueError):
    def __init__(self, chunk_idx: int):
        super().__init__(f"could not parse findings for chunk {chunk_idx}")
        self.chunk_idx = chunk_idx


def _first_array(text: str) -> str:
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    start = text.find("[")
    if start < 0:
        raise ValueError("missing array")
    depth = 0
    in_string = False
    escaped = False
    for pos in range(start, len(text)):
        char = text[pos]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return text[start : pos + 1]
    raise ValueError("unterminated array")


def extract_chunk(llm: LLM, model: str, chunk: Chunk) -> list[Finding]:
    prompt = f"{PROMPT_HEADER}\n\nCONVERSATION EXCERPT:\n{chunk.text}"
    response = llm.generate(
        model, prompt, json_mode=True, hint="stage:extract"
    )
    try:
        value = json.loads(
            _first_array(response)
        )
        if not isinstance(value, list):
            raise ValueError("not a list")
        findings = []
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("finding is not an object")
            if not isinstance(item.get("text"), str) or not item["text"].strip():
                raise ValueError("finding text must be a non-empty string")
            if not isinstance(item.get("kind"), str):
                raise ValueError("finding kind must be a string")
            conf_raw = item.get("conf")
            if isinstance(conf_raw, bool) or not isinstance(conf_raw, (int, float)):
                raise ValueError("finding conf must be numeric")
            conf = float(conf_raw)
            if not math.isfinite(conf) or not 0.0 <= conf <= 1.0:
                raise ValueError("finding conf must be between 0 and 1")
            text = " ".join(item["text"].split())[:280]
            kind = item["kind"]
            if kind not in KINDS:
                kind = "fact"
            findings.append(Finding(kind=kind, text=text, chunk_idx=chunk.idx, conf=conf))
        return findings
    except Exception as exc:
        raise ExtractError(chunk.idx) from exc

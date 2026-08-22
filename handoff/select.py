"""Stage A: deterministic chunking and embedding-assisted selection."""
from __future__ import annotations

import math
import re

from handoff.config import CHUNK_TOKENS, EXTRACT_BUDGET_TOKENS
from handoff.models import Chunk, Conversation, LLM, approx_tokens

PROBES = (
    "the user's goal",
    "decisions made",
    "preferences and constraints",
    "open threads",
)

# ``ASSISTANT: `` is the longest role label. With the repository's chars/3.6
# estimate, three tokens is the smallest target that can contain that prefix
# plus at least one content character without exceeding the target.
MIN_CHUNK_TOKENS = 3


def chunk(convs: list[Conversation], chunk_tokens: int = CHUNK_TOKENS) -> list[Chunk]:
    """Chunk each conversation independently, preferring whole-turn boundaries."""
    if chunk_tokens < MIN_CHUNK_TOKENS:
        raise ValueError(
            f"chunk_tokens must be at least {MIN_CHUNK_TOKENS} "
            "to preserve role prefixes"
        )
    result: list[Chunk] = []
    for conv in convs:
        pending: list[tuple[int, str, str]] = []

        def emit() -> None:
            nonlocal pending
            if not pending:
                return
            combined = "\n\n".join(text for _, _, text in pending)
            item = Chunk(
                idx=len(result),
                conv_id=conv.id,
                text=combined,
                approx_tokens=approx_tokens(combined),
                turn_start=pending[0][0],
                turn_end=pending[-1][0] + 1,
            )
            item._turn_total = len(conv.turns)  # selection-only metadata
            item._user_chars = sum(len(text) for _, role, text in pending if role == "user")
            item._assistant_chars = sum(
                len(text) for _, role, text in pending if role == "assistant"
            )
            item._user_has_question = any(
                role == "user" and "?" in text for _, role, text in pending
            )
            result.append(item)
            pending = []

        max_chars = max(1, int(chunk_tokens * 3.6))
        for turn_idx, turn in enumerate(conv.turns):
            labelled = f"{turn.role.upper()}: {turn.text.strip()}"
            if approx_tokens(labelled) <= chunk_tokens:
                candidate = "\n\n".join(
                    [*(text for _, _, text in pending), labelled]
                )
                if pending and approx_tokens(candidate) > chunk_tokens:
                    emit()
                pending.append((turn_idx, turn.role, labelled))
                continue

            emit()
            # A huge turn is the only case where a turn boundary may be split.
            prefix = f"{turn.role.upper()}: "
            body = turn.text.strip()
            while body:
                allowance = max(1, max_chars - len(prefix))
                piece, body = body[:allowance], body[allowance:]
                labelled_piece = prefix + piece
                pending = [(turn_idx, turn.role, labelled_piece)]
                emit()
        emit()
    return result


def _cosine(left: list[float], right: list[float]) -> float:
    denom = math.sqrt(sum(x * x for x in left)) * math.sqrt(sum(x * x for x in right))
    return sum(x * y for x, y in zip(left, right)) / denom if denom else 0.0


def salience(chunk: Chunk, probe_vecs: list[list[float]], embed_fn) -> float:
    vector = embed_fn([chunk.text])[0]
    score = max((_cosine(vector, probe) for probe in probe_vecs), default=0.0)
    user_has_question = getattr(chunk, "_user_has_question", None)
    if user_has_question is None:
        blocks = re.split(
            r"(?m)(?=^(?:USER|ASSISTANT|SYSTEM):\s)", chunk.text
        )
        user_has_question = any(
            block.startswith("USER:") and "?" in block for block in blocks
        )
    if user_has_question:
        score += 0.15
    turn_total = max(1, getattr(chunk, "_turn_total", chunk.turn_end))
    if chunk.turn_end > turn_total * 0.8:
        score += 0.15
    if getattr(chunk, "_user_chars", 0) > getattr(chunk, "_assistant_chars", 0):
        score += 0.15
    return score


def select(
    convs: list[Conversation],
    llm: LLM,
    prefs_model: str,
    budget: int = EXTRACT_BUDGET_TOKENS,
) -> tuple[list[Chunk], dict]:
    budget = max(0, int(budget))
    chunks = chunk(convs)
    if not chunks:
        return [], {"n_chunks": 0, "n_selected": 0, "tokens_selected": 0}
    probe_vecs = llm.embed(prefs_model, list(PROBES))
    chunk_vecs = llm.embed(prefs_model, [item.text for item in chunks])
    vector_by_idx = {item.idx: vector for item, vector in zip(chunks, chunk_vecs)}
    scores = {
        item.idx: salience(item, probe_vecs, lambda _texts, i=item: [vector_by_idx[i.idx]])
        for item in chunks
    }

    mandatory_items: list[Chunk] = []
    for item in [chunks[0], *chunks[-2:]]:
        if not any(existing.idx == item.idx for existing in mandatory_items):
            mandatory_items.append(item)
    mandatory = {item.idx for item in mandatory_items}
    chosen: list[Chunk] = []
    used = 0
    # A hard caller budget wins when it is physically too small for all three
    # invariant chunks. Keep invariant chunks in their declared priority order
    # whenever each one fits; zero/negative budgets select nothing.
    for item in mandatory_items:
        if used + item.approx_tokens <= budget:
            chosen.append(item)
            used += item.approx_tokens
    for item in sorted(chunks, key=lambda c: (-scores[c.idx], c.idx)):
        if item.idx in mandatory:
            continue
        if used + item.approx_tokens <= budget:
            chosen.append(item)
            used += item.approx_tokens
    chosen.sort(key=lambda c: c.idx)
    return chosen, {
        "n_chunks": len(chunks),
        "n_selected": len(chosen),
        "tokens_selected": used,
        "mandatory_omitted": len(mandatory) - sum(
            item.idx in mandatory for item in chosen
        ),
    }

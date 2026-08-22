"""Target-aware rendering and Capsule construction."""
from __future__ import annotations

from handoff.models import Capsule, Conversation, Turn, approx_tokens

TARGET_PRESETS = {
    "chatgpt": {
        "framing": "Please use this capsule to continue the work in ChatGPT without reopening settled context.",
        "budget_hint": "compact",
        "section_order": ("what_this_is", "the_user", "goal", "decisions", "constraints_preferences", "open_threads"),
    },
    "claude": {
        "framing": "Please treat this as prior context when continuing the work in Claude.",
        "budget_hint": "compact",
        "section_order": ("what_this_is", "the_user", "goal", "decisions", "constraints_preferences", "open_threads"),
    },
    "gemini": {
        "framing": "Please use this handoff as working context when continuing in Gemini.",
        "budget_hint": "compact",
        "section_order": ("what_this_is", "the_user", "goal", "decisions", "constraints_preferences", "open_threads"),
    },
    "generic": {
        "framing": "Please use this portable handoff to continue the work in the receiving assistant.",
        "budget_hint": "compact",
        "section_order": ("what_this_is", "the_user", "goal", "decisions", "constraints_preferences", "open_threads"),
    },
}

_LAYOUT = (
    ("What this is", "what_this_is"),
    ("The user", "the_user"),
    ("Goal", "goal"),
    ("Decisions made", "decisions"),
    ("Constraints & preferences", "constraints_preferences"),
    ("Open threads", "open_threads"),
)


def _trim_turn(turn: Turn) -> str:
    text = " ".join(turn.text.split())
    if len(text) > 1200:
        text = text[:1199].rstrip() + "…"
    return f"**{turn.role.title()}:** {text}"


def coherent_tail(turns: list[Turn]) -> list[Turn]:
    """Return the newest user turn and its newest following assistant reply.

    A trailing user turn is an unmatched request and is shown alone. With no
    user turn, the latest assistant turn is shown alone. System turns do not
    displace conversational context.
    """
    conversational = [turn for turn in turns if turn.role in ("user", "assistant")]
    if not conversational:
        return []
    last_user = next(
        (index for index in range(len(conversational) - 1, -1, -1)
         if conversational[index].role == "user"),
        None,
    )
    if last_user is None:
        return [conversational[-1]]
    replies = [
        turn for turn in conversational[last_user + 1:] if turn.role == "assistant"
    ]
    return [conversational[last_user], replies[-1]] if replies else [conversational[last_user]]


def assemble(
    sections: dict[str, str],
    conv: Conversation,
    tail_turns: list[Turn],
    target: str,
    stats: dict,
) -> str:
    preset = TARGET_PRESETS.get(target, TARGET_PRESETS["generic"])
    source = conv.source.replace("_", " ")
    blocks = [f"# Context capsule — handoff from {source}", preset["framing"]]
    content = {"what_this_is": f"Conversation: {conv.title}. Source: {source}."}
    content.update(sections)
    headings = {key: heading for heading, key in _LAYOUT}
    for key in preset["section_order"]:
        heading = headings[key]
        blocks.append(f"## {heading}\n{content.get(key, '').strip() or '- Not established.'}")
    tail = "\n\n".join(_trim_turn(turn) for turn in tail_turns[-2:])
    blocks.append(f"## Where we left off\n{tail or '- No tail turns were available.'}")
    tokens_in = int(stats.get("approx_tokens_in", conv.approx_tokens))
    body = "\n\n".join(blocks)
    tokens_out = approx_tokens(body)
    for _ in range(4):
        footer = f"≈{tokens_in:,} tokens → ≈{tokens_out:,} tokens (local, approx)"
        rendered = f"{body}\n\n{footer}"
        final_count = approx_tokens(rendered)
        if final_count == tokens_out:
            return rendered
        tokens_out = final_count
    return rendered


def build_capsule(
    sections: dict[str, str],
    conv: Conversation,
    tail_turns: list[Turn],
    target: str,
    stats: dict,
) -> Capsule:
    markdown = assemble(sections, conv, tail_turns, target, stats)
    return Capsule(
        target=target,
        markdown=markdown,
        approx_tokens_in=int(stats.get("approx_tokens_in", conv.approx_tokens)),
        approx_tokens_out=approx_tokens(markdown),
        model_chain=list(stats.get("model_chain", [])),
        warnings=list(stats.get("warnings", [])),
        degraded=bool(stats.get("degraded", False)),
        elapsed_s=float(stats.get("elapsed_s", 0.0)),
    )


def savings_badge(capsule_or_in, approx_out: int | None = None) -> str:
    if isinstance(capsule_or_in, Capsule):
        approx_in = capsule_or_in.approx_tokens_in
        approx_out = capsule_or_in.approx_tokens_out
    else:
        approx_in = int(capsule_or_in)
        approx_out = int(approx_out or 0)
    pct = round(100 * (1 - approx_out / approx_in)) if approx_in else 0
    sign = "−" if pct >= 0 else "+"
    return f"{approx_in:,} → {approx_out:,} tokens ({sign}{abs(pct)}%, approx)"

"""Stage C: condense typed findings into capsule sections."""
from __future__ import annotations

import re

from handoff.config import SYNTH_MAX_FINDINGS, SYNTH_OUT_MAX_CHARS
from handoff.models import Conversation, Finding, LLM

SECTION_NAMES = {
    "the user": "the_user",
    "goal": "goal",
    "decisions made": "decisions",
    "constraints & preferences": "constraints_preferences",
    "constraints and preferences": "constraints_preferences",
    "open threads": "open_threads",
}


def _dedupe(findings: list[Finding]) -> list[Finding]:
    unique: dict[str, Finding] = {}
    for finding in findings:
        key = finding.text.strip().lower()
        previous = unique.get(key)
        if previous is None or (finding.conf, finding.chunk_idx) > (
            previous.conf,
            previous.chunk_idx,
        ):
            unique[key] = finding
    return sorted(
        unique.values(), key=lambda item: (-item.conf, -item.chunk_idx, item.text.lower())
    )[:SYNTH_MAX_FINDINGS]


def _parse_sections(reply: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in reply.splitlines():
        match = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        if match:
            current = SECTION_NAMES.get(match.group(1).strip().lower())
            if current:
                sections.setdefault(current, [])
            continue
        if current is not None:
            sections[current].append(line)
    return {key: "\n".join(lines).strip() for key, lines in sections.items()}


def synthesize(
    llm: LLM,
    model: str,
    findings: list[Finding],
    conv: Conversation,
    stats: dict,
) -> dict[str, str]:
    chosen = _dedupe(findings)
    quoted = "\n".join(
        f">> [{item.kind}; conf={item.conf:.2f}; chunk={item.chunk_idx}] {item.text}"
        for item in chosen
    )
    prompt = f"""Create a compact handoff digest for {conv.title!r}.
Return these markdown headings exactly: The user, Goal, Decisions made,
Constraints & preferences, Open threads. Be faithful to the findings.

{quoted}"""
    sections = _parse_sections(llm.generate(model, prompt, hint="stage:synthesize"))
    kind_map = {
        "the_user": ("fact", "preference"),
        "goal": ("goal",),
        "decisions": ("decision",),
        "constraints_preferences": ("constraint", "preference"),
        "open_threads": ("open_thread",),
    }
    for section, kinds in kind_map.items():
        if sections.get(section, "").strip():
            continue
        matching = [item.text for item in chosen if item.kind in kinds]
        if not matching and section == "the_user":
            matching = [item.text for item in chosen[:3]]
        sections[section] = "\n".join(f"- {text}" for text in matching)
    if not any(value.strip() for value in sections.values()):
        sections["the_user"] = "- No reliable structured findings were available."

    # Keep the synthesizer's output globally bounded while preserving content
    # in every required section. Reserve a deterministic placeholder for each
    # remaining section before assigning space to the current one.
    placeholder = "- Not established."
    keys = list(kind_map)
    remaining = SYNTH_OUT_MAX_CHARS
    for index, key in enumerate(keys):
        value = sections.get(key, "").strip() or placeholder
        reserved = len(placeholder) * (len(keys) - index - 1)
        allowance = max(len(placeholder), remaining - reserved)
        if len(value) > allowance:
            value = value[: max(1, allowance - 1)].rstrip() + "…"
        sections[key] = value
        remaining = max(0, remaining - len(sections[key]))
    return sections

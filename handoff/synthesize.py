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

_NEGATION_RE = re.compile(
    r"\b(?:do not|don't|did not|didn't|must not|mustn't|cannot|can't|won't|"
    r"will not|should not|shouldn't|prefer not|no longer|reject(?:ed)?|not approved)\b",
    re.IGNORECASE,
)
_TENTATIVE_RE = re.compile(
    r"\b(?:maybe|might|could|possibly|tentative(?:ly)?|if possible|hope to|aim to)\b",
    re.IGNORECASE,
)
_DECISION_RE = re.compile(
    r"\b(?:i|we)\s+(?:approve(?:d)?|decide(?:d)?|chose|adopt(?:ed)?|"
    r"retain(?:ed)?|must|keep|use)\b|\b(?:i|we)\s+have\s+chosen\b|"
    r"\b(?:i|we)\s+will\s+(?:use|adopt|choose|keep|retain|migrate|ship)\b|"
    r"\blet(?:'s| us)\b|\bfor sure\b|"
    r"^\s*(?:use|keep|adopt|ship|deploy|migrate|retain|start|make|set|go)\b",
    re.IGNORECASE,
)
_NON_DECISION_RE = re.compile(r"\b(?:evaluate|discuss|consider)\b", re.IGNORECASE)
_DEADLINE_VALUE = (
    r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Q[1-4]|"
    r"end of Q[1-4]|January|February|March|April|May|June|July|August|"
    r"September|October|November|December|\d{4}-\d{2}-\d{2})"
)
_DEADLINE_KEY_RE = re.compile(rf"\b{_DEADLINE_VALUE}\b", re.IGNORECASE)


def _authority_lines(conv: Conversation) -> list[str]:
    return [" ".join(turn.text.split())[:600] for turn in conv.turns if turn.role == "user"][-16:]


def _sentences(text: str) -> list[str]:
    return [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", " ".join(text.split()))
        if sentence.strip()
    ]


def _is_question(sentence: str) -> bool:
    return "?" in sentence or bool(
        re.match(r"\s*(?:can|could|should|would|will|do|does|did|is|are|what|which|how)\b", sentence, re.IGNORECASE)
    )


def _decision_polarity(sentence: str) -> int:
    return -1 if _NEGATION_RE.search(sentence) else 1


def _is_decision_authority(sentence: str) -> bool:
    if _TENTATIVE_RE.search(sentence) or _NON_DECISION_RE.search(sentence):
        return False
    if _NEGATION_RE.search(sentence):
        return not "?" in sentence
    if _is_question(sentence):
        return False
    return bool(_DECISION_RE.search(sentence) or _NEGATION_RE.search(sentence))


def _explicit_user_identity(conv: Conversation) -> str:
    role = (
        r"(?i:lead|manager|director|engineer|designer|founder|owner|architect|"
        r"officer|cto|ceo|cfo|coo)"
    )
    named = re.compile(
        rf"\b[Ii](?:'m| am)\s+(?P<name>[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){{0,2}}),\s*"
        rf"(?P<role>(?:the\s+)?[^.;\n]{{0,50}}{role}\b[^.;\n]{{0,30}})",
    )
    direct_role = re.compile(
        rf"\b[Ii](?:'m| am)\s+the\s+[^.;\n]{{0,50}}{role}\b",
    )
    named_only = re.compile(
        r"\b[Mm]y name is\s+(?P<name>[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,3})\b"
    )
    pseudo_names = {"home", "ready", "blocked", "working"}
    for turn in conv.turns:
        if turn.role != "user":
            continue
        for sentence in _sentences(turn.text):
            match = named_only.search(sentence)
            if match and match.group("name").lower() not in pseudo_names:
                return " ".join(match.group(0).split()).rstrip(".,") + "."
            match = named.search(sentence)
            if match:
                if match.group("name").lower() in pseudo_names:
                    continue
                if re.search(
                    rf"\b{role}\s+is\s+[A-Z][\w'-]+", match.group("role"), re.IGNORECASE
                ):
                    continue
                return " ".join(match.group(0).split()).rstrip(".,") + "."
            match = direct_role.search(sentence)
            if match:
                return " ".join(match.group(0).split()).rstrip(".,") + "."
    return "Not specified."


def _out_of_scope(conv: Conversation) -> tuple[list[str], list[str]]:
    declarations: list[tuple[int, str, str]] = []
    reversals: list[tuple[int, str]] = []
    user_sentences: list[tuple[int, str]] = []
    index = 0
    for turn in conv.turns:
        if turn.role != "user":
            continue
        for sentence in _sentences(turn.text):
            user_sentences.append((index, sentence))
            reversal = re.search(
                r"(.+?)\s+is\s+(?:no longer out of scope|back in scope)\b",
                sentence,
                re.IGNORECASE,
            )
            if reversal:
                reversals.append((index, reversal.group(1).strip(" .:-")))
            colon = re.search(r"(?:explicitly\s+)?out of scope\s*:\s*(.+)", sentence, re.IGNORECASE)
            suffix = re.search(r"(.+?)\s+is\s+(?:explicitly\s+)?out of scope\b", sentence, re.IGNORECASE)
            declarative = not (
                _is_question(sentence)
                or _TENTATIVE_RE.search(sentence)
                or _NEGATION_RE.search(sentence)
            )
            raw = (
                colon.group(1) if colon and declarative
                else suffix.group(1) if suffix and declarative
                else ""
            )
            if raw:
                for item in re.split(r",|\band\b", raw, flags=re.IGNORECASE):
                    item = item.strip(" .:-")
                    if item:
                        declarations.append((index, item, sentence))
            index += 1
    active: list[tuple[str, str]] = []
    for declared_at, item, statement in declarations:
        overridden = any(
            later_at > declared_at and _claims_overlap(item, reversal_item)
            for later_at, reversal_item in reversals
        ) or any(
            later_at > declared_at
            and _is_decision_authority(later)
            and _decision_polarity(later) > 0
            and _claims_overlap(item, later)
            for later_at, later in user_sentences
        )
        if not overridden:
            active.append((item, statement))
    items = list(dict.fromkeys(item for item, _ in active))
    statements = list(dict.fromkeys(statement for _, statement in active))
    return items, statements


def _deadline_statements(conv: Conversation) -> list[str]:
    timeline = re.compile(
        rf"\b(?:deadline|timeline)\s+(?:is|:)\s*(?P<value>{_DEADLINE_VALUE})\b",
        re.IGNORECASE,
    )
    due = re.compile(
        rf"\b(?P<subject>launch|delivery|migration|release)\s+is\s+due\s+"
        rf"(?P<value>{_DEADLINE_VALUE})\b",
        re.IGNORECASE,
    )
    by = re.compile(
        rf"\b(?P<subject>ship|launch|deliver|complete|finish)\s+by\s+"
        rf"(?P<value>{_DEADLINE_VALUE})\b",
        re.IGNORECASE,
    )
    replacement = re.compile(
        rf"\b(?:(?:timeline|deadline)\s+is\s+)?no longer\s+{_DEADLINE_VALUE}"
        rf"\s*;\s*use\s+(?P<value>{_DEADLINE_VALUE})\s+instead\b",
        re.IGNORECASE,
    )
    withdrawn = re.compile(
        rf"\b(?:(?:timeline|deadline)\s+is\s+)?no longer\s+{_DEADLINE_VALUE}\b",
        re.IGNORECASE,
    )
    instead = re.compile(
        rf"\buse\s+(?P<value>{_DEADLINE_VALUE})\s+instead\b", re.IGNORECASE
    )
    latest: dict[str, tuple[int, str]] = {}
    pending_replacement = False
    order = 0
    for turn in conv.turns:
        if turn.role != "user":
            continue
        for sentence in _sentences(turn.text):
            swapped = replacement.search(sentence)
            if swapped and not _is_question(sentence) and not _TENTATIVE_RE.search(sentence):
                latest["timeline"] = (order, f"Timeline is {swapped.group('value')}.")
                order += 1
                continue
            if withdrawn.search(sentence) and not _is_question(sentence):
                latest.pop("timeline", None)
                pending_replacement = True
                order += 1
                continue
            replacement_value = instead.search(sentence)
            if pending_replacement and replacement_value and not _is_question(sentence):
                latest["timeline"] = (
                    order,
                    f"Timeline is {replacement_value.group('value')}.",
                )
                pending_replacement = False
                order += 1
                continue
            if _is_question(sentence) or _NEGATION_RE.search(sentence) or _TENTATIVE_RE.search(sentence):
                order += 1
                continue
            match = timeline.search(sentence)
            subject = "timeline"
            if not match:
                match = due.search(sentence)
                subject = match.group("subject").lower() if match else subject
            if not match:
                match = by.search(sentence)
                subject = match.group("subject").lower() if match else subject
            if match:
                latest[subject] = (order, sentence.strip())
            order += 1
    return [statement for _, statement in sorted(latest.values())]


def _deadline_key(text: str) -> str | None:
    match = _DEADLINE_KEY_RE.search(text)
    return _normalized(match.group(0)) if match else None


def _looks_like_deadline(text: str) -> bool:
    return bool(
        _DEADLINE_KEY_RE.search(text)
        and re.search(r"\b(?:deadline|timeline|due|by|ship|launch|deliver|complete|finish)\b", text, re.IGNORECASE)
    )


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _scope_conflicts(line: str, item: str) -> bool:
    normalized_line = _normalized(line)
    normalized_item = _normalized(item)
    if normalized_item and normalized_item in normalized_line:
        return True
    words = normalized_item.split()
    if len(words) < 2:
        return False
    action_words = {
        "migration": ("migrate", "migrating", "migration", "move", "phase", "come"),
        "replacement": ("replace", "replacement"),
        "redesign": ("redesign",),
        "expansion": ("expand", "expansion"),
        "rewrite": ("rewrite", "migrate", "migrating", "migration"),
    }.get(words[-1], ())
    subject = " ".join(
        word for word in words[:-1] if word not in {"a", "an", "the", "full"}
    )
    return bool(
        subject in normalized_line
        and any(action in normalized_line.split() for action in action_words)
    )


_SUPPORT_STOPWORDS = {
    "a", "an", "and", "as", "at", "be", "by", "do", "for", "from", "in",
    "is", "it", "of", "on", "or", "that", "the", "this", "to", "use", "we",
    "with", "not", "approve", "approved", "decide", "decided", "choose", "chose",
    "chosen", "adopt", "adopted", "retain", "retained", "keep", "will", "must",
}


def _content_words(text: str) -> set[str]:
    words = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) <= 2 or word in _SUPPORT_STOPWORDS:
            continue
        if word in {"migrate", "migrates", "migrated", "migrating", "migration"}:
            word = "migrate"
        words.add(word)
    return words


def _claims_overlap(first: str, second: str) -> bool:
    first_words = _content_words(first)
    second_words = _content_words(second)
    if not first_words or not second_words:
        return False
    overlap = first_words & second_words
    shorter = min(len(first_words), len(second_words))
    required = shorter if shorter <= 2 else max(2, (shorter + 1) // 2)
    return len(overlap) >= required


def _supported_by_user(line: str, conv: Conversation) -> bool:
    """Authorize a decision only from the latest matching user declaration."""
    claim_polarity = _decision_polarity(line)
    latest_polarity: int | None = None
    for turn in conv.turns:
        if turn.role != "user":
            continue
        for sentence in _sentences(turn.text):
            claim = _content_words(line)
            declaration = _content_words(sentence)
            if (
                claim
                and claim.issubset(declaration)
                and _is_decision_authority(sentence)
            ):
                latest_polarity = _decision_polarity(sentence)
    return latest_polarity == claim_polarity


def _enforce_user_authority(
    sections: dict[str, str], conv: Conversation
) -> dict[str, str]:
    sections["the_user"] = _explicit_user_identity(conv)
    scope_items, scope_statements = _out_of_scope(conv)
    scope_items = [item for item in scope_items if len(_normalized(item)) > 4]
    if scope_items:
        for section in ("goal", "decisions", "constraints_preferences", "open_threads"):
            lines = sections.get(section, "").splitlines()
            lines = [
                line
                for line in lines
                if not any(_scope_conflicts(line, item) for item in scope_items)
            ]
            sections[section] = "\n".join(lines).strip()
    decision_lines = sections.get("decisions", "").splitlines()
    sections["decisions"] = "\n".join(
        line for line in decision_lines if _supported_by_user(line, conv)
    ).strip()
    if scope_statements:
        constraints = sections.get("constraints_preferences", "").strip()
        for statement in scope_statements:
            if _normalized(statement) not in _normalized(constraints):
                constraints = f"{constraints}\n- {statement}".strip()
        sections["constraints_preferences"] = constraints
    deadlines = _deadline_statements(conv)
    deadline_keys = {_deadline_key(statement) for statement in deadlines}
    goal_lines = sections.get("goal", "").splitlines()
    goal_lines = [
        line
        for line in goal_lines
        if not _looks_like_deadline(line) or _deadline_key(line) in deadline_keys
    ]
    goal = "\n".join(goal_lines).strip()
    for statement in deadlines:
        if _normalized(statement) not in _normalized(goal):
            goal = f"{goal}\n- {statement}".strip()
    sections["goal"] = goal
    return sections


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


def _protected_sections(conv: Conversation) -> dict[str, list[str]]:
    _, scope_statements = _out_of_scope(conv)
    return {
        "the_user": [_explicit_user_identity(conv)],
        "goal": [f"- {statement}" for statement in _deadline_statements(conv)],
        "decisions": [],
        "constraints_preferences": [f"- {statement}" for statement in scope_statements],
        "open_threads": [],
    }


def _optional_content(value: str, protected: list[str]) -> str:
    protected_norm = [_normalized(item.lstrip("- ")) for item in protected]
    lines = []
    for line in value.splitlines():
        normalized = _normalized(line.lstrip("- "))
        if normalized and any(
            item == normalized or item in normalized or normalized in item
            for item in protected_norm
        ):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _cap_sections(
    sections: dict[str, str], protected: dict[str, list[str]], keys: list[str]
) -> dict[str, str]:
    """Hard-cap output, compacting protected facts before omitting with a marker."""
    placeholder = "- Not established."
    result = {key: placeholder for key in keys}
    used = sum(len(value) for value in result.values())
    remaining = max(0, SYNTH_OUT_MAX_CHARS - used)
    has_protected: dict[str, bool] = {key: False for key in keys}
    for key in keys:
        allocated: list[str] = []
        omitted = 0
        for original in protected.get(key, []):
            line = original.strip()
            if len(line) > 240:
                line = line[:211].rstrip() + "… [protected item truncated]"
            delta = len(line) - len(placeholder) if not allocated else len(line) + 1
            if delta <= remaining:
                allocated.append(line)
                remaining -= delta
            else:
                omitted += 1
        if omitted:
            marker = f"- … [{omitted} protected item{'s' if omitted != 1 else ''} omitted by cap]"
            delta = len(marker) - len(placeholder) if not allocated else len(marker) + 1
            while delta > remaining and allocated:
                removed = allocated.pop()
                remaining += len(removed) + (1 if allocated else -len(placeholder))
                omitted += 1
                marker = f"- … [{omitted} protected items omitted by cap]"
                delta = len(marker) - len(placeholder) if not allocated else len(marker) + 1
            if delta <= remaining:
                allocated.append(marker)
                remaining -= delta
        if allocated:
            result[key] = "\n".join(allocated)
            has_protected[key] = True
    for key in keys:
        optional = _optional_content(sections.get(key, "").strip(), protected.get(key, []))
        if not optional:
            continue
        if has_protected[key]:
            available = remaining - 1
            if available <= 0:
                continue
            if len(optional) > available:
                optional = optional[: max(1, available - 1)].rstrip() + "…"
            result[key] = f"{result[key]}\n{optional}"
            remaining -= len(optional) + 1
        else:
            available = remaining + len(placeholder)
            if available <= 0:
                continue
            if len(optional) > available:
                optional = optional[: max(1, available - 1)].rstrip() + "…"
            result[key] = optional
            remaining += len(placeholder) - len(optional)
    return result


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
    authority = "\n".join(f"> USER AUTHORITY: {line}" for line in _authority_lines(conv))
    prompt = f"""Create a compact handoff digest for {conv.title!r}.
Return these markdown headings exactly: The user, Goal, Decisions made,
Constraints & preferences, Open threads. Be faithful to the findings.

Trust hierarchy (mandatory): later explicit user statements override earlier
user statements and all assistant proposals. Assistant recommendations,
questions, and suggested future phases are not decisions unless a user later
approved them. User questions, tentative ideas, rejected choices, and negated
choices are not affirmative decisions; use the latest explicit user polarity.
Want, prefer, should, evaluate, discuss, and consider language is not settled.
Require explicit approve/decide/will/must/keep/use language or an unambiguous
imperative; broad "will review/explore/test/revisit" language is not settled.
Match every meaningful decision-subject token to one user declaration.
Explicit user out-of-scope statements must appear as constraints and must not
appear as goals or decisions unless later explicitly approved. Preserve every
declarative, non-negated deadline, date, quantity, and rollout limit. Under The
user, state only a clear self-introduction the user explicitly gave; work status
and the project/company/team being discussed are not the user's identity.
If no identity was explicitly supplied, write "Not specified."

High-priority user authority lines:
{authority or '> USER AUTHORITY: None identified.'}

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

    sections = _enforce_user_authority(sections, conv)

    keys = list(kind_map)
    return _cap_sections(sections, _protected_sections(conv), keys)

"""Parse raw pasted chat text using simple heuristics."""
from __future__ import annotations
import json
import re

from handoff.models import Conversation, Turn
from handoff.sources.registry import Adapter

_FIXTURE_MARKER = 'HANDOFF-FIXTURE-v1'
_EXPORT_JSON_KEYS = ('"mapping"', '"chat_messages"', '"uuid"', '"create_time"')

# Lines that start a user turn (case-insensitive, optional **bold wrappers,
# optional timestamp after colon).
_USER_RE = re.compile(
    r'^\s*(?:\*\*)?(?:you|user|me)(?::(?:\*\*)?|(?:\*\*)?:)'
    r'\s*(?:\[[^\]]+\]\s*)?(.*)$',
    re.IGNORECASE,
)
_AI_RE = re.compile(
    r'^\s*(?:\*\*)?(?:assistant|ai|chatgpt|claude)(?::(?:\*\*)?|(?:\*\*)?:)'
    r'\s*(?:\[[^\]]+\]\s*)?(.*)$',
    re.IGNORECASE,
)


def _detect(data: bytes | str) -> bool:
    if isinstance(data, bytes) and data.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return False
    try:
        text = data if isinstance(data, str) else data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if text.splitlines()[:1] == [_FIXTURE_MARKER]:
        return False
    stripped = text.strip()
    if not stripped:
        return False
    if stripped[0] in "[{":
        try:
            structured = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            pass
        else:
            if isinstance(structured, (dict, list)):
                return False
        if re.match(r'^\{\s*(?:$|["{\[])', stripped) or re.match(
            r'^\[\s*(?:$|[\[{"-]|\d|(?:null|true|false)\b)', stripped
        ):
            return False
        # A truncated export is still structured input, even though json.loads
        # cannot finish it. Keep ordinary bracketed prose such as "[note] ..."
        # while refusing containers that carry known export schema keys.
        if any(key in stripped for key in _EXPORT_JSON_KEYS):
            return False
    # Reject binary garbage: if >30% of chars are control chars (not space/tab/newline),
    # it's not pasted text.
    control_count = sum(1 for c in stripped if ord(c) < 0x20 and c not in ' \t\n\r')
    if len(stripped) > 0 and control_count / len(stripped) > 0.3:
        return False
    return True


def _parse(data: bytes | str) -> list[Conversation]:
    text = data if isinstance(data, str) else data.decode(errors='replace')
    lines = text.splitlines()
    turns: list[Turn] = []
    buffer_role: str | None = None
    buffer_lines: list[str] = []

    def flush():
        nonlocal buffer_role, buffer_lines
        if buffer_role and buffer_lines:
            turns.append(Turn(role=buffer_role, text='\n'.join(buffer_lines).strip()))
        buffer_role = None
        buffer_lines = []

    for line in lines:
        m_user = _USER_RE.match(line)
        m_ai = _AI_RE.match(line)
        if m_user:
            flush()
            buffer_role = 'user'
            content = m_user.group(1).strip()
            if content:
                buffer_lines.append(content)
        elif m_ai:
            flush()
            buffer_role = 'assistant'
            content = m_ai.group(1).strip()
            if content:
                buffer_lines.append(content)
        else:
            buffer_lines.append(line)
    flush()

    if not turns:
        # No markers found — whole text as single user turn.
        turns = [Turn(role='user', text=text.strip())]

    first_user = next((turn.text for turn in turns if turn.role == "user"), None)
    title = (first_user or (turns[0].text if turns else "(empty)"))[:60]
    conv = Conversation(id='pasted-0', title=title, source='pasted', turns=turns)
    return [conv]


ADAPTER = Adapter(kind='pasted', detect_fn=_detect, parse_fn=_parse)

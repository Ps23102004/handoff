"""Import and preview transcript files for the handoff application."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

# Maximum raw transcript size that will be accepted (50 MB).
MAX_RAW_SIZE = 50 * 1024 * 1024
_CHARS_PER_TOKEN = 4


@dataclass
class ParsedMessage:
    """A single message within a parsed transcript."""

    role: str
    content: str
    timestamp: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "content": self.content,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
        }


@dataclass
class TranscriptPreview:
    """A lightweight preview of a parsed transcript."""

    format_detected: str
    turn_count: int
    approx_tokens: int
    title: str
    messages: List[ParsedMessage]
    snippet: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format_detected": self.format_detected,
            "turn_count": self.turn_count,
            "approx_tokens": self.approx_tokens,
            "title": self.title,
            "messages": [m.to_dict() for m in self.messages],
            "snippet": self.snippet,
        }


def _decode(raw: Union[bytes, str]) -> str:
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)


def _check_size(raw: Union[bytes, str]) -> None:
    if isinstance(raw, bytes):
        size = len(raw)
    else:
        size = len(raw.encode("utf-8", errors="replace"))
    if size > MAX_RAW_SIZE:
        raise ValueError(f"Transcript exceeds maximum allowed size of {MAX_RAW_SIZE} bytes")


def _looks_like_claude_jsonl(text: str) -> bool:
    sample = text[:8192]
    for line in sample.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        if "type" in obj and obj["type"] in ("user", "assistant", "progress", "tool_use", "result", "system"):
            return True
        if "role" in obj and isinstance(obj.get("content"), (str, list)):
            return True
    return False


def _looks_like_chatgpt_json(text: str) -> bool:
    sample = text.strip()
    if not (sample.startswith("{") or sample.startswith("[")):
        return False
    try:
        data = json.loads(text[:32768] if len(text) > 32768 else text)
    except Exception:
        return False
    if isinstance(data, dict):
        if "messages" in data or "mapping" in data or "conversation_id" in data or "title" in data:
            return True
    if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
        if "mapping" in data[0] or ("role" in data[0] and "content" in data[0]):
            return True
    return False


def _looks_like_markdown(text: str) -> bool:
    sample = text[:8192]
    patterns = [
        r"^##\s+(User|Assistant|Human|Claude)",
        r"^\*\*(User|Assistant|Human|Claude):\*\*",
        r"^###\s+(User|Assistant)",
    ]
    for pat in patterns:
        if re.search(pat, sample, re.MULTILINE | re.IGNORECASE):
            return True
    return False


def detect_format(raw_bytes_or_str: Union[bytes, str]) -> str:
    """Auto-detect the format of a transcript."""
    _check_size(raw_bytes_or_str)
    text = _decode(raw_bytes_or_str)
    if _looks_like_claude_jsonl(text):
        return "claude_jsonl"
    if _looks_like_chatgpt_json(text):
        return "chatgpt_json"
    if _looks_like_markdown(text):
        return "markdown"
    return "plaintext"


def parse_transcript(raw_bytes_or_str: Union[bytes, str], max_turns: int = 500) -> List[ParsedMessage]:
    """Parse raw bytes or text into a structured list of ParsedMessage objects."""
    _check_size(raw_bytes_or_str)
    fmt = detect_format(raw_bytes_or_str)
    text = _decode(raw_bytes_or_str)

    if fmt == "claude_jsonl":
        return _parse_claude_jsonl(text, max_turns)
    if fmt == "chatgpt_json":
        return _parse_chatgpt_json(text, max_turns)
    if fmt == "markdown":
        return _parse_markdown(text, max_turns)
    return _parse_plaintext(text, max_turns)


def _parse_claude_jsonl(text: str, max_turns: int) -> List[ParsedMessage]:
    messages: List[ParsedMessage] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue

        msg_type = obj.get("type", "")
        if msg_type == "progress":
            continue

        role = "user" if msg_type == "user" else "assistant" if msg_type in ("assistant", "result") else "tool" if msg_type == "tool_use" else obj.get("role", "system")
        content = obj.get("content", "")
        if isinstance(content, list):
            content = " ".join(
                c.get("text", "") if isinstance(c, dict) else str(c)
                for c in content
            )
        else:
            content = str(content)

        ts = obj.get("timestamp")
        messages.append(ParsedMessage(role=role, content=content, timestamp=ts, metadata=obj))
        if len(messages) >= max_turns:
            break
    return messages


def _parse_chatgpt_json(text: str, max_turns: int) -> List[ParsedMessage]:
    messages: List[ParsedMessage] = []
    try:
        data = json.loads(text)
    except Exception:
        return _parse_plaintext(text, max_turns)

    raw_msgs: List[Dict[str, Any]] = []
    if isinstance(data, dict):
        if "messages" in data and isinstance(data["messages"], list):
            raw_msgs = data["messages"]
        elif "mapping" in data and isinstance(data["mapping"], dict):
            for node in data["mapping"].values():
                if isinstance(node, dict) and "message" in node and isinstance(node["message"], dict):
                    raw_msgs.append(node["message"])
    elif isinstance(data, list):
        raw_msgs = [item for item in data if isinstance(item, dict)]

    for m in raw_msgs:
        role = m.get("role") or (m.get("author", {}).get("role") if isinstance(m.get("author"), dict) else "user")
        content_val = m.get("content", "")
        if isinstance(content_val, dict):
            parts = content_val.get("parts", [])
            content = "\n".join(str(p) for p in parts)
        elif isinstance(content_val, list):
            content = "\n".join(str(p) for p in content_val)
        else:
            content = str(content_val)

        ts = m.get("create_time") or m.get("timestamp")
        messages.append(ParsedMessage(role=str(role), content=content, timestamp=int(ts) if ts else None))
        if len(messages) >= max_turns:
            break

    return messages if messages else _parse_plaintext(text, max_turns)


def _parse_markdown(text: str, max_turns: int) -> List[ParsedMessage]:
    messages: List[ParsedMessage] = []
    lines = text.splitlines()
    current_role: Optional[str] = None
    current_lines: List[str] = []

    for line in lines:
        match = re.match(r"^(?:##|\*\*)\s*(User|Assistant|Human|Claude)(?:\*\*)?:?\s*(.*)$", line, re.IGNORECASE)
        if match:
            if current_role and current_lines:
                messages.append(ParsedMessage(role=current_role.lower(), content="\n".join(current_lines).strip()))
                if len(messages) >= max_turns:
                    return messages
                current_lines = []
            role_name = match.group(1).lower()
            current_role = "user" if role_name in ("user", "human") else "assistant"
            remainder = match.group(2).strip()
            if remainder:
                current_lines.append(remainder)
        elif current_role is not None:
            current_lines.append(line)

    if current_role and current_lines:
        messages.append(ParsedMessage(role=current_role.lower(), content="\n".join(current_lines).strip()))

    return messages if messages else _parse_plaintext(text, max_turns)


def _parse_plaintext(text: str, max_turns: int) -> List[ParsedMessage]:
    messages: List[ParsedMessage] = []
    blocks = re.split(r"\n(?=(?:User|Assistant|Human|Claude):)", text, flags=re.IGNORECASE)
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        match = re.match(r"^(User|Assistant|Human|Claude):\s*(.*)$", block, re.DOTALL | re.IGNORECASE)
        if match:
            role = "user" if match.group(1).lower() in ("user", "human") else "assistant"
            messages.append(ParsedMessage(role=role, content=match.group(2).strip()))
        else:
            messages.append(ParsedMessage(role="user", content=block))
        if len(messages) >= max_turns:
            break
    return messages


def preview_transcript(raw_bytes_or_str: Union[bytes, str], filename: str = "transcript") -> TranscriptPreview:
    """Generate a lightweight preview with turn count, token estimate, and snippet."""
    _check_size(raw_bytes_or_str)
    fmt = detect_format(raw_bytes_or_str)
    messages = parse_transcript(raw_bytes_or_str)

    total_chars = sum(len(m.content) for m in messages)
    approx_tokens = total_chars // _CHARS_PER_TOKEN

    title = filename
    if fmt == "chatgpt_json":
        try:
            data = json.loads(_decode(raw_bytes_or_str))
            if isinstance(data, dict) and data.get("title"):
                title = str(data["title"])
        except Exception:
            pass
    elif messages:
        first_line = messages[0].content.splitlines()[0][:60]
        if first_line:
            title = first_line

    snippet = messages[0].content[:200] if messages else ""

    return TranscriptPreview(
        format_detected=fmt,
        turn_count=len(messages),
        approx_tokens=approx_tokens,
        title=title,
        messages=messages,
        snippet=snippet,
    )


def merge_transcripts(previews_or_messages: List[Union[List[ParsedMessage], TranscriptPreview]]) -> List[ParsedMessage]:
    """Merge multiple parsed message streams or previews."""
    flat: List[ParsedMessage] = []
    for item in previews_or_messages:
        if isinstance(item, TranscriptPreview):
            flat.extend(item.messages)
        elif isinstance(item, list):
            for sub in item:
                if isinstance(sub, TranscriptPreview):
                    flat.extend(sub.messages)
                else:
                    flat.append(sub)

    timestamped = [m for m in flat if m.timestamp is not None]
    untimestamped = [m for m in flat if m.timestamp is None]

    timestamped.sort(key=lambda m: m.timestamp)  # type: ignore
    return timestamped + untimestamped

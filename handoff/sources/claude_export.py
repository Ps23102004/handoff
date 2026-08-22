"""Parse Claude conversations.json export (raw JSON array or ZIP containing it)."""
from __future__ import annotations
import io
import json
import zipfile

from handoff.models import Conversation, Turn
from handoff.sources.registry import Adapter


def _try_unzip(data: bytes) -> bytes:
    """If *data* is a ZIP containing conversations.json, return that file's bytes."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            if "conversations.json" not in names:
                raise ValueError(f"ZIP lacks conversations.json; has: {names}")
            return zf.read("conversations.json")
    except zipfile.BadZipFile:
        return b""
    except (KeyError, OSError, RuntimeError) as exc:
        raise ValueError(f"cannot read conversations.json from ZIP: {exc}") from exc


_SENDER_MAP = {"human": "user", "assistant": "assistant"}


def _detect(data: bytes | str) -> bool:
    raw = data if isinstance(data, bytes) else data.encode()
    try:
        inner = _try_unzip(raw)
        obj = json.loads(inner if inner else raw)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return False
    return (
        isinstance(obj, list)
        and any(
            isinstance(item, dict)
            and "uuid" in item
            and "chat_messages" in item
            for item in obj
        )
    )


def _parse(data: bytes | str) -> list[Conversation]:
    raw = data if isinstance(data, bytes) else data.encode()
    unzipped = _try_unzip(raw)
    json_bytes = unzipped if unzipped else raw
    items = json.loads(json_bytes)

    convs: list[Conversation] = []
    all_warnings: list[str] = []

    if not isinstance(items, list):
        ADAPTER.warnings = ["top-level export is not an array"]
        return []

    for i, item in enumerate(items):
        if not isinstance(item, dict):
            all_warnings.append(f"conversation item {i} is not an object")
            continue
        if "chat_messages" not in item:
            all_warnings.append(f"conversation item {i} has no chat_messages field")
            continue
        raw_title = item.get("name")
        title = raw_title if isinstance(raw_title, str) and raw_title else "(untitled)"
        raw_id = item.get("uuid")
        conv_id = raw_id if isinstance(raw_id, str) and raw_id else f"claude-{i}"
        raw_ts = item.get("created_at")
        ts_base = raw_ts if isinstance(raw_ts, str) else None

        turns: list[Turn] = []
        raw_messages = item.get("chat_messages", [])
        if not isinstance(raw_messages, list):
            all_warnings.append(f"chat_messages in {conv_id} is not an array")
            messages = []
        else:
            messages = raw_messages
        for msg_idx, msg in enumerate(messages):
            if not isinstance(msg, dict):
                all_warnings.append(f"message {msg_idx} in {conv_id} is not an object")
                continue
            sender = msg.get("sender", "")
            if not isinstance(sender, str):
                all_warnings.append(f"sender in message {msg_idx} of {conv_id} is not a string")
                continue
            role = _SENDER_MAP.get(sender)
            if role is None:
                all_warnings.append(f"unknown sender {sender!r} in {conv_id}")
                continue
            raw_text = msg.get("text")
            if raw_text is not None and not isinstance(raw_text, str):
                all_warnings.append(f"message {msg_idx} text in {conv_id} is not a string")
                continue
            text = (raw_text or "").strip()
            if not text:
                continue
            raw_msg_ts = msg.get("created_at")
            ts = raw_msg_ts if isinstance(raw_msg_ts, str) and raw_msg_ts else ts_base
            turns.append(Turn(role=role, text=text, ts=ts))

        convs.append(Conversation(id=conv_id, title=title, source="claude_export", turns=turns))

    ADAPTER.warnings = all_warnings
    return convs


ADAPTER = Adapter(kind="claude_export", detect_fn=_detect, parse_fn=_parse)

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
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, Exception):
        return b""
    names = zf.namelist()
    if "conversations.json" not in names:
        raise ValueError(f"ZIP lacks conversations.json; has: {names}")
    return zf.read("conversations.json")


_SENDER_MAP = {"human": "user", "assistant": "assistant"}


def _detect(data: bytes | str) -> bool:
    raw = data if isinstance(data, bytes) else data.encode()
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
        if "conversations.json" in zf.namelist():
            # Peek inside to confirm Claude shape (has uuid field).
            try:
                inner = json.loads(zf.read("conversations.json")[:4096])
                if isinstance(inner, list) and inner and "uuid" in inner[0]:
                    return True
            except (json.JSONDecodeError, ValueError):
                pass
    except (zipfile.BadZipFile, Exception):
        pass
    # Raw JSON array where items have "uuid" and "chat_messages".
    try:
        obj = json.loads(raw[:4096])
    except (json.JSONDecodeError, ValueError):
        return False
    return (isinstance(obj, list) and obj and "uuid" in obj[0]
            and "chat_messages" in obj[0])


def _parse(data: bytes | str) -> list[Conversation]:
    raw = data if isinstance(data, bytes) else data.encode()
    unzipped = _try_unzip(raw)
    json_bytes = unzipped if unzipped else raw
    items = json.loads(json_bytes)

    convs: list[Conversation] = []
    all_warnings: list[str] = []

    for i, item in enumerate(items):
        title = item.get("name") or "(untitled)"
        conv_id = item.get("uuid") or f"claude-{i}"
        ts_base = item.get("created_at")  # already ISO str or None

        turns: list[Turn] = []
        for msg in item.get("chat_messages") or []:
            sender = msg.get("sender", "")
            role = _SENDER_MAP.get(sender)
            if role is None:
                if sender:
                    all_warnings.append(f"unknown sender {sender!r} in {conv_id}")
                continue
            text = (msg.get("text") or "").strip()
            if not text:
                continue
            ts = msg.get("created_at") or ts_base
            turns.append(Turn(role=role, text=text, ts=ts))

        convs.append(Conversation(id=conv_id, title=title, source="claude_export", turns=turns))

    ADAPTER.warnings = all_warnings
    return convs


ADAPTER = Adapter(kind="claude_export", detect_fn=_detect, parse_fn=_parse)

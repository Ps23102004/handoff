"""Parse ChatGPT conversations.json export (raw JSON array or ZIP containing it)."""
from __future__ import annotations
import io
import json
import zipfile
from datetime import datetime, timezone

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


def _walk_mapping(item: dict) -> tuple[list[Turn], list[str]]:
    """Follow children_ids chain through mapping nodes to produce ordered turns."""
    mapping = item.get("mapping") or {}
    if not mapping:
        return [], ["item has no mapping"]

    # Find the root: node whose id is NOT in any other node's children_ids.
    child_ids_all: set[str] = set()
    for node in mapping.values():
        for cid in node.get("children_ids") or []:
            child_ids_all.add(cid)
    roots = [nid for nid in mapping if nid not in child_ids_all]
    if not roots:
        return [], ["no root node found in mapping"]

    turns: list[Turn] = []
    warnings: list[str] = []
    visited: set[str] = set()

    def walk(node_id: str) -> None:
        if node_id in visited:
            return
        visited.add(node_id)
        node = mapping.get(node_id)
        if node is None:
            return
        msg = node.get("message")
        if msg is None:
            # Leaf / tool-use node with no message — follow children then return.
            for cid in node.get("children_ids") or []:
                walk(cid)
            return

        role = (msg.get("author") or {}).get("role", "")
        if role in ("tool", "unknown"):
            for cid in node.get("children_ids") or []:
                walk(cid)
            return
        if role not in ("user", "assistant", "system"):
            warnings.append(f"unknown role {role!r} in node {node_id}")
            for cid in node.get("children_ids") or []:
                walk(cid)
            return

        content = msg.get("content") or {}
        content_type = content.get("content_type", "")
        if content_type == "text":
            parts = content.get("parts")
            if isinstance(parts, list):
                text = " ".join(p for p in parts if isinstance(p, str))
            elif isinstance(parts, str):
                text = parts
            else:
                text = ""
        else:
            # Non-text content — skip but follow children.
            for cid in node.get("children_ids") or []:
                walk(cid)
            return

        text = text.strip()
        if text:
            turns.append(Turn(role=role, text=text))

        for cid in node.get("children_ids") or []:
            walk(cid)

    for root_id in roots:
        walk(root_id)
    return turns, warnings


def _detect(data: bytes | str) -> bool:
    raw = data if isinstance(data, bytes) else data.encode()
    # ZIP with conversations.json inside — peek to confirm ChatGPT shape.
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
        if "conversations.json" in zf.namelist():
            inner = json.loads(zf.read("conversations.json")[:4096])
            if isinstance(inner, list) and inner and "mapping" in inner[0]:
                return True
    except (zipfile.BadZipFile, json.JSONDecodeError, ValueError, KeyError, Exception):
        pass
    # Raw JSON array where items have a "mapping" key (ChatGPT shape)
    try:
        obj = json.loads(raw[:4096])  # peek at start
    except (json.JSONDecodeError, ValueError):
        return False
    if isinstance(obj, list) and obj and "mapping" in obj[0]:
        return True
    return False


def _parse(data: bytes | str) -> list[Conversation]:
    raw = data if isinstance(data, bytes) else data.encode()
    unzipped = _try_unzip(raw)
    json_bytes = unzipped if unzipped else raw
    items = json.loads(json_bytes)

    convs: list[Conversation] = []
    all_warnings: list[str] = []

    for i, item in enumerate(items):
        title = item.get("title") or "(untitled)"
        conv_id = item.get("id") or f"chatgpt-{i}"
        ct = item.get("create_time")
        ts_base = None
        if ct is not None:
            try:
                ts_base = datetime.fromtimestamp(float(ct), tz=timezone.utc).isoformat()
            except (OSError, OverflowError, ValueError):
                pass

        turns, warnings = _walk_mapping(item)
        all_warnings.extend(warnings)
        if ts_base and turns:
            turns[0].ts = ts_base

        convs.append(Conversation(id=conv_id, title=title, source="chatgpt_export", turns=turns))

    # Store warnings on the adapter (reset by registry before each parse call)
    ADAPTER.warnings = all_warnings
    return convs


ADAPTER = Adapter(kind="chatgpt_export", detect_fn=_detect, parse_fn=_parse)

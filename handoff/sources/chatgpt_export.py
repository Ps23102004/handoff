"""Parse ChatGPT conversations.json export (raw JSON array or ZIP containing it)."""
from __future__ import annotations
import io
import json
import zipfile
from datetime import datetime, timezone

from handoff.models import Conversation, Turn
from handoff.sources.registry import Adapter


def _warn_once(warnings: list[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)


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


def _children(node: object, node_id: object, warnings: list[str]) -> list[str]:
    if not isinstance(node, dict):
        _warn_once(warnings, f"node {node_id!r} is not an object")
        return []
    children = node.get("children_ids") or []
    if not isinstance(children, list):
        _warn_once(warnings, f"children_ids in node {node_id!r} is not a list")
        return []
    valid = [child for child in children if isinstance(child, str)]
    if len(valid) != len(children):
        _warn_once(warnings, f"node {node_id!r} has non-string child ids")
    return valid


def _walk_mapping(item: dict) -> tuple[list[Turn], list[str]]:
    """Follow children_ids chain through mapping nodes to produce ordered turns."""
    warnings: list[str] = []
    mapping = item.get("mapping") or {}
    if not isinstance(mapping, dict):
        return [], ["item mapping is not an object"]
    if not mapping:
        return [], ["item has no mapping"]

    # Find the root: node whose id is NOT in any other node's children_ids.
    child_ids_all: set[str] = set()
    for node_id, node in mapping.items():
        for cid in _children(node, node_id, warnings):
            child_ids_all.add(cid)
    roots = [nid for nid in mapping if nid not in child_ids_all]
    if not roots:
        return [], ["no root node found in mapping"]

    turns: list[Turn] = []
    visited: set[object] = set()
    # Explicit depth-first stack avoids Python's recursion limit on long but
    # valid conversations. Reversing roots and children preserves the same
    # pre-order traversal as the former recursive walker.
    stack: list[object] = list(reversed(roots))
    while stack:
        node_id = stack.pop()
        if node_id in visited:
            continue
        visited.add(node_id)
        node = mapping.get(node_id)
        if not isinstance(node, dict):
            _warn_once(warnings, f"node {node_id!r} is not an object")
            continue
        children = _children(node, node_id, warnings)
        stack.extend(reversed(children))
        msg = node.get("message")
        if msg is None:
            continue
        if not isinstance(msg, dict):
            warnings.append(f"message in node {node_id!r} is not an object")
            continue

        author = msg.get("author") or {}
        if not isinstance(author, dict):
            warnings.append(f"author in node {node_id!r} is not an object")
            author = {}
        role = author.get("role", "")
        if role == "tool":
            continue
        if role not in ("user", "assistant", "system"):
            warnings.append(f"unknown role {role!r} in node {node_id}")
            continue

        content = msg.get("content") or {}
        if not isinstance(content, dict):
            warnings.append(f"content in node {node_id!r} is not an object")
            continue
        content_type = content.get("content_type", "")
        if content_type == "text":
            parts = content.get("parts")
            if isinstance(parts, list):
                text = " ".join(p for p in parts if isinstance(p, str))
            elif isinstance(parts, str):
                text = parts
            elif isinstance(content.get("text"), str):
                text = content["text"]
            else:
                warnings.append(f"text content in node {node_id!r} has no text parts")
                text = ""
        else:
            continue

        text = text.strip()
        if text:
            turns.append(Turn(role=role, text=text))
    return turns, warnings


def _detect(data: bytes | str) -> bool:
    raw = data if isinstance(data, bytes) else data.encode()
    try:
        inner = _try_unzip(raw)
        obj = json.loads(inner if inner else raw)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError):
        return False
    return (
        isinstance(obj, list)
        and any(isinstance(item, dict) and "mapping" in item for item in obj)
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
        if "mapping" not in item:
            all_warnings.append(f"conversation item {i} has no mapping field")
            continue
        raw_title = item.get("title")
        title = raw_title if isinstance(raw_title, str) and raw_title else "(untitled)"
        raw_id = item.get("id")
        conv_id = raw_id if isinstance(raw_id, str) and raw_id else f"chatgpt-{i}"
        ct = item.get("create_time")
        ts_base = None
        if ct is not None:
            try:
                ts_base = datetime.fromtimestamp(float(ct), tz=timezone.utc).isoformat()
            except (OSError, OverflowError, TypeError, ValueError):
                all_warnings.append(f"invalid create_time in {conv_id}")

        turns, warnings = _walk_mapping(item)
        all_warnings.extend(warnings)
        if ts_base:
            for turn in turns:
                turn.ts = ts_base

        convs.append(Conversation(id=conv_id, title=title, source="chatgpt_export", turns=turns))

    # Store warnings on the adapter (reset by registry before each parse call)
    ADAPTER.warnings = all_warnings
    return convs


ADAPTER = Adapter(kind="chatgpt_export", detect_fn=_detect, parse_fn=_parse)

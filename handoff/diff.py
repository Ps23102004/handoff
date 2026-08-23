"""Line, section, and semantic diff computation between capsule texts."""
from __future__ import annotations

import difflib
from typing import Any, Dict, List, Optional


def compute_line_diff(old_text: str, new_text: str) -> List[Dict[str, Any]]:
    """Return an ordered list of line-level diff operations between two texts."""
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    result: List[Dict[str, Any]] = []
    old_no = 1
    new_no = 1

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for line in old_lines[i1:i2]:
                result.append({
                    "type": "context",
                    "line": line,
                    "line_no_old": old_no,
                    "line_no_new": new_no,
                })
                old_no += 1
                new_no += 1
        elif tag == "delete":
            for line in old_lines[i1:i2]:
                result.append({
                    "type": "del",
                    "line": line,
                    "line_no_old": old_no,
                    "line_no_new": None,
                })
                old_no += 1
        elif tag == "insert":
            for line in new_lines[j1:j2]:
                result.append({
                    "type": "add",
                    "line": line,
                    "line_no_old": None,
                    "line_no_new": new_no,
                })
                new_no += 1
        elif tag == "replace":
            for line in old_lines[i1:i2]:
                result.append({
                    "type": "del",
                    "line": line,
                    "line_no_old": old_no,
                    "line_no_new": None,
                })
                old_no += 1
            for line in new_lines[j1:j2]:
                result.append({
                    "type": "add",
                    "line": line,
                    "line_no_old": None,
                    "line_no_new": new_no,
                })
                new_no += 1

    return result


def compute_diff_stats(old_text: str, new_text: str) -> Dict[str, int]:
    """Return additions, deletions, and total change count between two texts."""
    diff = compute_line_diff(old_text, new_text)
    adds = sum(1 for op in diff if op["type"] == "add")
    dels = sum(1 for op in diff if op["type"] == "del")
    return {"additions": adds, "deletions": dels, "total_changes": adds + dels}


def compute_section_diff(old_text: str, new_text: str) -> List[Dict[str, Any]]:
    """Compare markdown header sections between two versions."""
    old_headers = [line.strip() for line in old_text.splitlines() if line.strip().startswith("#")]
    new_headers = [line.strip() for line in new_text.splitlines() if line.strip().startswith("#")]
    matcher = difflib.SequenceMatcher(None, old_headers, new_headers)
    result: List[Dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for h in old_headers[i1:i2]:
                result.append({"type": "context", "header": h})
        elif tag == "delete":
            for h in old_headers[i1:i2]:
                result.append({"type": "del", "header": h})
        elif tag == "insert":
            for h in new_headers[j1:j2]:
                result.append({"type": "add", "header": h})
        elif tag == "replace":
            for h in old_headers[i1:i2]:
                result.append({"type": "del", "header": h})
            for h in new_headers[j1:j2]:
                result.append({"type": "add", "header": h})

    return result

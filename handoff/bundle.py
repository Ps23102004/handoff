"""Versioned .handoff archive bundling, inspection, and import engine."""
from __future__ import annotations

import json
import os
import stat
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from handoff.__init__ import __version__ as APP_VERSION
from handoff.repository import Repository
from handoff.store import Database

MAX_MEMBERS = 1000
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_COMPRESSION_RATIO = 100.0


class BundleError(Exception):
    """Raised when bundle inspection, creation, or import violates constraints."""


def _validate_archive_security(zf: zipfile.ZipFile) -> None:
    """Validate archive against zip bombs, path traversal, symlinks, and duplicates."""
    namelist = zf.namelist()
    if len(namelist) > MAX_MEMBERS:
        raise BundleError(f"Bundle contains {len(namelist)} members, exceeding limit of {MAX_MEMBERS}")

    seen_names: Set[str] = set()
    total_uncompressed = 0
    total_compressed = 0

    for zinfo in zf.infolist():
        fname = zinfo.filename

        # Duplicate member check
        if fname in seen_names:
            raise BundleError(f"Duplicate entry {fname!r} in bundle archive")
        seen_names.add(fname)

        # Path traversal and absolute path defense
        if fname.startswith("/") or fname.startswith("\\") or ":" in fname:
            raise BundleError(f"Absolute path or drive letter detected in member {fname!r}")

        parts = Path(fname).parts
        if ".." in parts:
            raise BundleError(f"Directory traversal detected in member {fname!r}")

        # Symlink check (Unix mode high bits)
        mode = zinfo.external_attr >> 16
        if mode != 0 and stat.S_ISLNK(mode):
            raise BundleError(f"Symlinks are forbidden in bundle archive: {fname!r}")

        total_uncompressed += zinfo.file_size
        total_compressed += zinfo.compress_size

        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise BundleError(
                f"Bundle uncompressed size exceeds maximum allowed {MAX_UNCOMPRESSED_BYTES} bytes"
            )

    # Zip bomb compression ratio check (for payloads > 1MB)
    if total_uncompressed > 1024 * 1024 and total_compressed > 0:
        ratio = total_uncompressed / total_compressed
        if ratio > MAX_COMPRESSION_RATIO:
            raise BundleError(f"Suspicious compression ratio ({ratio:.1f}:1), rejecting zip bomb")


def export_bundle(
    workspace_id: str,
    dest_path: str | Path,
    repo: Optional[Repository] = None,
    include_raw_text: bool = False,
) -> Path:
    """Export a workspace and all its child objects into a versioned .handoff bundle."""
    repository = repo if repo is not None else Repository()
    workspace = repository.get_workspace(workspace_id)
    if workspace is None:
        raise BundleError(f"Workspace {workspace_id!r} not found")

    sources = repository.list_sources(workspace_id)
    runs = repository.list_runs(workspace_id, limit=10000)
    capsules = repository.list_capsules(workspace_id)

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    manifest = {
        "version": 1,
        "handoff_version": APP_VERSION,
        "created_at": int(time.time()),
        "workspace": workspace,
        "sources_count": len(sources),
        "runs_count": len(runs),
        "capsules_count": len(capsules),
    }

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        zf.writestr("workspace.json", json.dumps(workspace, indent=2))

        for s in sources:
            source_data = dict(s)
            if not include_raw_text or workspace.get("retention_policy") != "keep":
                source_data["raw_text"] = None
            zf.writestr(f"sources/{s['id']}.json", json.dumps(source_data, indent=2))

        for r in runs:
            zf.writestr(f"runs/{r['id']}.json", json.dumps(dict(r), indent=2))

        for c in capsules:
            cap_data = dict(c)
            cap_data["edges"] = repository.get_edges(c["id"])
            zf.writestr(f"capsules/{c['id']}.json", json.dumps(cap_data, indent=2))

    return dest


def inspect_bundle(bundle_path: str | Path) -> Dict[str, Any]:
    """Inspect and return bundle manifest metadata without extracting files."""
    path = Path(bundle_path)
    if not path.is_file():
        raise FileNotFoundError(f"Bundle file not found: {path}")

    with zipfile.ZipFile(path, "r") as zf:
        _validate_archive_security(zf)

        if "manifest.json" not in zf.namelist():
            raise BundleError("Missing manifest.json in bundle")

        manifest_raw = zf.read("manifest.json").decode("utf-8")
        try:
            manifest = json.loads(manifest_raw)
        except Exception as exc:
            raise BundleError(f"Malformed manifest.json: {exc}") from exc

        if not isinstance(manifest, dict) or "version" not in manifest:
            raise BundleError("Invalid manifest structure")

        if manifest["version"] > 1:
            raise BundleError(f"Unsupported bundle version {manifest['version']} (max supported: 1)")

        return manifest


def import_bundle(
    bundle_path: str | Path,
    repo: Optional[Repository] = None,
    name_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Safely unpack and import a .handoff bundle into the repository."""
    path = Path(bundle_path)
    manifest = inspect_bundle(path)
    repository = repo if repo is not None else Repository()

    with zipfile.ZipFile(path, "r") as zf:
        _validate_archive_security(zf)

        ws_data = json.loads(zf.read("workspace.json").decode("utf-8"))
        ws_name = name_override or ws_data.get("name", "Imported Workspace")
        retention = ws_data.get("retention_policy", "none")

        new_ws = repository.create_workspace(name=ws_name, retention_policy=retention)
        new_wid = new_ws["id"]

        # Import sources
        source_id_map: Dict[str, str] = {}
        for fname in zf.namelist():
            if fname.startswith("sources/") and fname.endswith(".json"):
                s_raw = json.loads(zf.read(fname).decode("utf-8"))
                created_source = repository.record_source(
                    workspace_id=new_wid,
                    name=s_raw.get("name", "source"),
                    source_type=s_raw.get("source_type", "doc"),
                    source_hash=s_raw.get("source_hash", ""),
                    raw_text=s_raw.get("raw_text"),
                )
                source_id_map[s_raw["id"]] = created_source["id"]

        # Import runs & capsules
        for fname in zf.namelist():
            if fname.startswith("runs/") and fname.endswith(".json"):
                r_raw = json.loads(zf.read(fname).decode("utf-8"))
                old_sid = r_raw.get("source_id")
                new_sid = source_id_map.get(old_sid) if old_sid else None
                warnings = json.loads(r_raw["warnings_json"]) if r_raw.get("warnings_json") else None

                created_run = repository.record_run(
                    workspace_id=new_wid,
                    target=r_raw.get("target", "generic"),
                    budget=r_raw.get("budget", 64000),
                    status=r_raw.get("status", "completed"),
                    source_id=new_sid,
                    model_name=r_raw.get("model_name"),
                    duration_ms=r_raw.get("duration_ms"),
                    warnings=warnings,
                )

                # Check if there is a capsule matching this run
                for cap_file in zf.namelist():
                    if cap_file.startswith("capsules/") and cap_file.endswith(".json"):
                        c_raw = json.loads(zf.read(cap_file).decode("utf-8"))
                        if c_raw.get("run_id") == r_raw["id"]:
                            repository.record_capsule(
                                run_id=created_run["id"],
                                workspace_id=new_wid,
                                markdown_text=c_raw.get("markdown_text", ""),
                                title=c_raw.get("title"),
                                goal=c_raw.get("goal"),
                                savings_tokens=c_raw.get("savings_tokens", 0),
                                edges=c_raw.get("edges"),
                            )

        return new_ws

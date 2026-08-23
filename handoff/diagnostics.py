"""Diagnostics bundle collector for the handoff application."""
from __future__ import annotations

import datetime
import hashlib
import json
import platform
import shutil
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import logging_local


class DiagnosticsCollector:
    """Collects diagnostics for the handoff application."""

    MAX_LOG_LINES = 500

    def collect(
        self,
        settings: Any = None,
        doctor_report: Optional[Dict[str, Any]] = None,
        include_logs: bool = True,
    ) -> Dict[str, Any]:
        report: Dict[str, Any] = {
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "platform": self._collect_platform(),
            "python": self._collect_python(),
            "storage": self._collect_storage(),
            "doctor": self._sanitize_doctor(doctor_report),
            "logs": self._collect_logs(settings) if include_logs else [],
        }
        return report

    def _collect_platform(self) -> Dict[str, Any]:
        return {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "processor": platform.processor(),
        }

    def _collect_python(self) -> Dict[str, Any]:
        return {
            "version": sys.version,
            "version_info": list(sys.version_info),
            "executable": self._redact_path(sys.executable),
        }

    def _collect_storage(self) -> Dict[str, Any]:
        try:
            usage = shutil.disk_usage(Path.home())
            return {
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
            }
        except Exception:
            return {"total_bytes": None, "used_bytes": None, "free_bytes": None}

    def _sanitize_doctor(self, report: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if report is None:
            return None
        sanitized: Dict[str, Any] = {}
        for key, value in report.items():
            lowered = key.lower()
            if isinstance(value, dict):
                sanitized[key] = self._sanitize_doctor(value)
            elif isinstance(value, list):
                sanitized[key] = [
                    self._sanitize_doctor(v) if isinstance(v, dict) else logging_local.redact_sensitive_text(str(v))
                    for v in value
                ]
            elif isinstance(value, str):
                sanitized[key] = logging_local.redact_sensitive_text(value)
            else:
                sanitized[key] = value
        return sanitized

    def _redact_path(self, value: Any) -> str:
        text = str(value)
        return logging_local.redact_sensitive_text(text)

    def _collect_logs(self, settings: Any) -> List[str]:
        log_path = self._resolve_log_path(settings)
        if not log_path or not Path(log_path).is_file():
            return []
        try:
            lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
            tail = lines[-self.MAX_LOG_LINES:]
            return [logging_local.redact_sensitive_text(line) for line in tail]
        except Exception:
            return []

    def _resolve_log_path(self, settings: Any) -> Optional[str]:
        if settings is None:
            return None
        try:
            return str(getattr(settings, "log_path", None) or "")
        except Exception:
            return None

    def export_bundle(
        self,
        output_path: str | Path,
        settings: Any = None,
        doctor_report: Optional[Dict[str, Any]] = None,
        include_logs: bool = True,
    ) -> Path:
        output_path = Path(output_path)
        self._guard_output_path(output_path)

        diagnostics = self.collect(settings, doctor_report=doctor_report, include_logs=include_logs)
        manifest = {
            "format_version": 1,
            "tool": "handoff",
            "generated_at": diagnostics.get("generated_at"),
            "platform": diagnostics.get("platform"),
        }

        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"manifest": manifest, "diagnostics": diagnostics}, indent=2, default=str)

        if output_path.suffix.lower() == ".zip":
            with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", json.dumps(manifest, indent=2))
                zf.writestr("diagnostics.json", payload)
        elif ".tar" in output_path.name.lower():
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                (tmp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                (tmp_dir / "diagnostics.json").write_text(payload, encoding="utf-8")
                mode = "w:gz" if output_path.name.endswith(".gz") else "w"
                with tarfile.open(output_path, mode) as tf:
                    for name in ("manifest.json", "diagnostics.json"):
                        tf.add(tmp_dir / name, arcname=name)
        else:
            output_path.write_text(payload, encoding="utf-8")

        return output_path

    def _guard_output_path(self, output_path: Path) -> None:
        if ".." in output_path.parts:
            raise ValueError("Refusing to write diagnostics archive with path traversal.")

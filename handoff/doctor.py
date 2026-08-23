"""Diagnostic tool running health checks for the handoff application."""
from __future__ import annotations

import json
import os
import platform
import socket
import sys
import urllib.request
from typing import Any, Dict, List, Optional

from handoff import appdirs
from handoff.settings import Settings
from handoff.store import Database

_SENSITIVE_ENV_PATTERNS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "AUTH", "CREDENTIAL")
_DEFAULT_OLLAMA_HOST = "127.0.0.1"
_DEFAULT_OLLAMA_PORT = 11434


def _looks_sensitive(name: str) -> bool:
    upper = name.upper()
    return any(p in upper for p in _SENSITIVE_ENV_PATTERNS)


def _redact_env(env: Dict[str, str]) -> Dict[str, str]:
    redacted: Dict[str, str] = {}
    for key, value in env.items():
        if _looks_sensitive(key):
            redacted[key] = f"***[redacted len={len(value)}]***"
        else:
            redacted[key] = value
    return redacted


def _check_python() -> Dict[str, Any]:
    ok = sys.version_info >= (3, 10)
    return {
        "check": "python_version",
        "ok": ok,
        "details": {
            "version": platform.python_version(),
            "required": ">=3.10",
        },
    }


def _check_dir(name: str, path_fn) -> Dict[str, Any]:
    try:
        p = path_fn()
        appdirs.ensure_dir(p, mode=0o700)
        writable = os.access(p, os.R_OK | os.W_OK)
        return {
            "check": f"{name}_directory",
            "ok": writable,
            "details": {"path": str(p), "writable": writable},
        }
    except Exception as exc:
        return {
            "check": f"{name}_directory",
            "ok": False,
            "details": {"reason": str(exc)},
        }


def _check_settings() -> Dict[str, Any]:
    try:
        s = Settings.load()
        return {
            "check": "settings",
            "ok": True,
            "details": {"port": s.port, "target": s.default_target, "budget": s.default_budget},
        }
    except Exception as exc:
        return {
            "check": "settings",
            "ok": False,
            "details": {"reason": str(exc)},
        }


def _check_database() -> Dict[str, Any]:
    try:
        with Database() as db:
            row = db.fetchone("SELECT count(*) FROM _schema_migrations")
            count = row[0] if row else 0
            return {
                "check": "database",
                "ok": True,
                "details": {"migrations_applied": count, "memory": db._is_memory},
            }
    except Exception as exc:
        return {
            "check": "database",
            "ok": False,
            "details": {"reason": str(exc)},
        }


def _check_ollama(host: str = _DEFAULT_OLLAMA_HOST, port: int = _DEFAULT_OLLAMA_PORT, timeout: float = 1.0) -> Dict[str, Any]:
    reachable = False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            reachable = True
    except OSError:
        reachable = False

    if not reachable:
        return {
            "check": "ollama",
            "ok": False,
            "details": {"reachable": False, "reason": "server not responding on loopback"},
        }

    try:
        req = urllib.request.Request(f"http://{host}:{port}/api/tags")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name") for m in payload.get("models", [])]
        return {
            "check": "ollama",
            "ok": True,
            "details": {"reachable": True, "models": models},
        }
    except Exception as exc:
        return {
            "check": "ollama",
            "ok": False,
            "details": {"reachable": True, "reason": str(exc)},
        }


def run_diagnostics(
    env: Optional[Dict[str, str]] = None,
    ollama_host: str = _DEFAULT_OLLAMA_HOST,
    ollama_port: int = _DEFAULT_OLLAMA_PORT,
) -> Dict[str, Any]:
    environment = env if env is not None else dict(os.environ)
    checks: List[Dict[str, Any]] = [
        _check_python(),
        _check_dir("data", appdirs.data_dir),
        _check_dir("config", appdirs.config_dir),
        _check_dir("cache", appdirs.cache_dir),
        _check_settings(),
        _check_database(),
        _check_ollama(host=ollama_host, port=ollama_port),
    ]
    # Overall is ok if python, directories, settings, and database pass (Ollama is optional for --no-llm)
    core_ok = all(c["ok"] for c in checks if c["check"] != "ollama")
    return {
        "ok": core_ok,
        "checks": checks,
        "environment": _redact_env(environment),
    }


def format_report(report: Dict[str, Any]) -> str:
    lines: List[str] = [
        "handoff system diagnostics",
        "=" * 40,
    ]
    for check in report.get("checks", []):
        mark = "[PASS]" if check.get("ok") else "[WARN]" if check.get("check") == "ollama" else "[FAIL]"
        name = check.get("check", "")
        details = check.get("details", {})
        det_str = ", ".join(f"{k}={v}" for k, v in details.items() if k != "models")
        if "models" in details:
            models_list = details["models"]
            det_str += f", models count={len(models_list)}"
        lines.append(f"{mark} {name}: {det_str}")
    lines.append("=" * 40)
    lines.append(f"Overall status: {'HEALTHY' if report.get('ok') else 'ACTION REQUIRED'}")
    return "\n".join(lines)

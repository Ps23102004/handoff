"""Structured local logging with automatic sensitive data redaction."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, Optional


class _SensitiveRedactor:
    """Compiles and applies regex patterns for sensitive data redaction."""

    _BEARER_RE = re.compile(r"(Bearer\s+)([A-Za-z0-9_\-\.~+/]+=*)", re.IGNORECASE)
    _SK_KEY_RE = re.compile(r"(sk-[A-Za-z0-9_\-\.~+/]{8,})")
    _API_KEY_RE = re.compile(r"((?:api[_-]?key|apikey)\s*=\s*)([A-Za-z0-9_\-\.~+/]{6,})", re.IGNORECASE)
    _AUTH_HEADER_RE = re.compile(
        r"((?:Authorization\s*:\s*)(?:Basic|Token|Digest|OAuth)\s+)([A-Za-z0-9_\-\.~+/]+=*)",
        re.IGNORECASE,
    )
    _PASSWORD_RE = re.compile(r'''((?:password|passwd|pass)\s*=\s*)([^\s&'"]+)''', re.IGNORECASE)
    _PATH_RE = re.compile(
        r'''(/(?:home|users|Users)/[\w.-]+/[^\s'"\)]+)|(/(?:etc|var|root|boot|proc|sys)/[^\s'"\)]+)'''
    )
    _SECRET_RE = re.compile(r"((?:secret|token|auth)\s*=\s*)([A-Za-z0-9_\-\.~+/]{6,})", re.IGNORECASE)

    def redact(self, text: str) -> str:
        """Apply all redaction patterns to the given text."""
        if not text:
            return text

        text = self._BEARER_RE.sub(r"\1[REDACTED]", text)
        text = self._AUTH_HEADER_RE.sub(r"\1[REDACTED]", text)
        text = self._SK_KEY_RE.sub("[REDACTED]", text)
        text = self._API_KEY_RE.sub(r"\1[REDACTED]", text)
        text = self._PASSWORD_RE.sub(r"\1[REDACTED]", text)
        text = self._SECRET_RE.sub(r"\1[REDACTED]", text)
        text = self._PATH_RE.sub("[REDACTED_PATH]", text)
        return text


_redactor = _SensitiveRedactor()


def redact_sensitive_text(text: str) -> str:
    """Redact API keys, tokens, passwords and private filesystem paths from text."""
    if not text:
        return text
    return _redactor.redact(text)


class _LocalRotatingFileHandler(RotatingFileHandler):
    """Rotating file handler that guarantees local-only disk writes."""

    def emit(self, record: logging.LogRecord) -> None:
        return super().emit(record)


class LocalLogger:
    """Structured local logger with automatic sensitive data redaction."""

    def __init__(
        self,
        log_dir: str = "logs",
        log_file: str = "handoff.log",
        max_bytes: int = 1_048_576,
        backup_count: int = 3,
        level: int = logging.INFO,
    ) -> None:
        self.log_dir = log_dir
        self.log_file = log_file
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self.redactor = _redactor
        self._lock = threading.Lock()
        self._logger = logging.getLogger(f"handoff.local.{id(self)}")
        self._logger.setLevel(level)
        self._logger.propagate = False

        os.makedirs(self.log_dir, exist_ok=True)
        log_path = os.path.join(self.log_dir, self.log_file)

        for handler in list(self._logger.handlers):
            if isinstance(handler, _LocalRotatingFileHandler):
                self._logger.removeHandler(handler)
                handler.close()

        file_handler = _LocalRotatingFileHandler(
            log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
        self._logger.addHandler(file_handler)
        self._log_path = log_path

    @property
    def log_path(self) -> str:
        return self._log_path

    def log_event(
        self,
        level: str,
        stage: str,
        message: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        redacted_message = self.redactor.redact(message or "")
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level.upper(),
            "stage": stage,
            "message": redacted_message,
            "metadata": metadata or {},
        }

        payload = json.dumps(event, default=str, ensure_ascii=False)
        log_func = getattr(self._logger, level.lower(), self._logger.info)
        log_func("[EVENT] %s", payload)
        return event

    def close(self) -> None:
        for handler in list(self._logger.handlers):
            handler.flush()
            handler.close()
            self._logger.removeHandler(handler)


def get_local_logger(**kwargs: Any) -> LocalLogger:
    return LocalLogger(**kwargs)

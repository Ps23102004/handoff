"""Application settings model for handoff.

The :class:`Settings` object holds runtime configuration and knows how to
persist itself to ``settings.json`` in a configuration directory. Secrets are
never written to disk in plaintext: values must be referenced as
``env:VAR_NAME`` or ``keychain:REF``.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, Optional

from handoff import appdirs

_SETTINGS_FILENAME = "settings.json"
_CORRUPT_SUFFIX = ".corrupt"

_SECRET_MARKERS = (
    "api_key",
    "apikey",
    "api-key",
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "access_key",
    "access-key",
    "auth",
    "credential",
    "credentials",
)

_REFERENCE_RE = re.compile(r"^(?:env|keychain):\S+$", re.IGNORECASE)


def _looks_like_secret(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _SECRET_MARKERS)


def _validate_value(key: str, value: Any) -> str:
    if not isinstance(value, str):
        return str(value)
    if _REFERENCE_RE.match(value):
        return value
    if _looks_like_secret(value) or _looks_like_secret(key):
        raise ValueError(
            f"Refusing to persist raw secret for key {key!r}; use an env: or keychain: reference instead"
        )
    return value


@dataclass
class Settings:
    """Runtime configuration for the handoff application."""

    port: int = 8799
    default_target: str = "generic"
    default_budget: int = 64000
    retention_policy: str = "none"
    theme: str = "system"
    active_workspace_id: str = "default"
    provider_profiles: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Settings":
        if not isinstance(data, dict):
            raise TypeError("Settings data must be a JSON object")
        known = {f.name for f in fields(cls)}
        kwargs = {key: value for key, value in data.items() if key in known}
        return cls(**kwargs)

    def _validate(self) -> None:
        for key, value in self.to_dict().items():
            if isinstance(value, str):
                _validate_value(key, value)
            elif isinstance(value, dict):
                for profile_key, profile_value in value.items():
                    if isinstance(profile_value, str):
                        _validate_value(f"{key}.{profile_key}", profile_value)
                    elif isinstance(profile_value, dict):
                        for nested_key, nested_value in profile_value.items():
                            if isinstance(nested_value, str):
                                _validate_value(
                                    f"{key}.{profile_key}.{nested_key}",
                                    nested_value,
                                )

    @classmethod
    def load(cls, config_dir: Optional[Path] = None) -> "Settings":
        if appdirs.is_ephemeral() and config_dir is None:
            return cls()

        target_dir = Path(config_dir) if config_dir is not None else appdirs.config_dir()
        path = target_dir / _SETTINGS_FILENAME
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, IOError):
            return cls()

        try:
            data = json.loads(raw)
            return cls.from_dict(data)
        except (json.JSONDecodeError, TypeError, ValueError):
            try:
                corrupt_path = path.with_name(path.name + _CORRUPT_SUFFIX)
                corrupt_path.write_text(raw, encoding="utf-8")
            except (OSError, IOError):
                pass
            return cls()

    def save(self, config_dir: Optional[Path] = None) -> None:
        self._validate()

        if appdirs.is_ephemeral() and config_dir is None:
            return

        target_dir = Path(config_dir) if config_dir is not None else appdirs.config_dir()
        appdirs.ensure_dir(target_dir, mode=0o700)
        target = target_dir / _SETTINGS_FILENAME

        payload = json.dumps(self.to_dict(), indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix="settings.", suffix=".tmp", dir=str(target_dir)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

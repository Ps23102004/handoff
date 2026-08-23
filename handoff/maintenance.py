"""Backup, update, and uninstall maintenance utilities for the handoff application."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

__all__ = ["MaintenanceManager"]

_MANIFEST_NAME = "backup_manifest.json"
_BAK_SUFFIX = ".bak"
_CHUNK_SIZE = 1024 * 1024


def _compute_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


class MaintenanceManager:
    """Provides backup, restore, and uninstall maintenance operations."""

    def __init__(self, settings: Any = None) -> None:
        self.settings = settings

    def _app_data_dir(self) -> Path:
        override = getattr(self.settings, "DATA_DIR", None) if self.settings else None
        if override:
            return Path(override)
        return Path(os.environ.get("HANDOFF_DATA_DIR", Path.home() / ".local" / "share" / "handoff"))

    def _db_path(self) -> Path:
        db = getattr(self.settings, "DB_PATH", None) if self.settings else None
        if db:
            return Path(db)
        return self._app_data_dir() / "handoff.db"

    def _config_dir(self) -> Path:
        cfg = getattr(self.settings, "CONFIG_DIR", None) if self.settings else None
        if cfg:
            return Path(cfg)
        return self._app_data_dir() / "config"

    def _cache_dir(self) -> Path:
        cache = getattr(self.settings, "CACHE_DIR", None) if self.settings else None
        if cache:
            return Path(cache)
        return self._app_data_dir() / "cache"

    def create_backup(self, backup_path: Union[Path, str], settings: Any = None) -> Path:
        if settings is not None:
            self.settings = settings

        backup_path = Path(backup_path)
        backup_path.parent.mkdir(parents=True, exist_ok=True)

        items_to_backup: List[Tuple[Path, str]] = []
        checksums: Dict[str, str] = {}

        db = self._db_path()
        if db.exists() and db.is_file():
            items_to_backup.append((db, "handoff.db"))
            checksums["handoff.db"] = _compute_sha256(db)

        config = self._config_dir()
        if config.exists() and config.is_dir():
            for child in config.rglob("*"):
                if child.is_file():
                    rel = str(Path("config") / child.relative_to(config))
                    items_to_backup.append((child, rel))
                    checksums[rel] = _compute_sha256(child)

        manifest = {
            "format_version": 1,
            "created_at": int(time.time()),
            "checksums": checksums,
        }

        is_zip = backup_path.suffix.lower() == ".zip"
        if is_zip:
            with zipfile.ZipFile(backup_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(_MANIFEST_NAME, json.dumps(manifest, indent=2))
                for file_path, arcname in items_to_backup:
                    zf.write(file_path, arcname)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                (tmp_dir / _MANIFEST_NAME).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                mode = "w:gz" if ".gz" in backup_path.name else "w"
                with tarfile.open(backup_path, mode) as tf:
                    tf.add(tmp_dir / _MANIFEST_NAME, arcname=_MANIFEST_NAME)
                    for file_path, arcname in items_to_backup:
                        tf.add(file_path, arcname=arcname)

        return backup_path

    def restore_backup(self, backup_path: Union[Path, str], settings: Any = None) -> bool:
        if settings is not None:
            self.settings = settings

        backup_path = Path(backup_path)
        if not backup_path.exists() or not backup_path.is_file():
            return False

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dest = Path(tmp)
            is_zip = backup_path.suffix.lower() == ".zip"
            try:
                if is_zip:
                    with zipfile.ZipFile(backup_path, "r") as zf:
                        zf.extractall(tmp_dest)
                else:
                    if ".gz" in backup_path.name:
                        import zlib
                        raw_bytes = backup_path.read_bytes()
                        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
                        decompressor.decompress(raw_bytes)
                        if decompressor.unused_data:
                            return False
                    mode = "r:gz" if ".gz" in backup_path.name else "r"
                    with tarfile.open(backup_path, mode) as tf:
                        tf.extractall(tmp_dest)
            except Exception:
                return False

            manifest_file = tmp_dest / _MANIFEST_NAME
            if not manifest_file.exists():
                return False

            try:
                manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
                checksums = manifest.get("checksums", {})
            except Exception:
                return False

            # Verify checksums of extracted contents
            for rel_name, expected_sha in checksums.items():
                extracted = tmp_dest / rel_name
                if not extracted.exists() or not extracted.is_file():
                    return False
                if _compute_sha256(extracted) != expected_sha:
                    return False

            # Apply restored items atomically
            db_target = self._db_path()
            db_extracted = tmp_dest / "handoff.db"
            if db_extracted.exists():
                db_target.parent.mkdir(parents=True, exist_ok=True)
                bak_db = db_target.with_suffix(db_target.suffix + _BAK_SUFFIX)
                had_db = db_target.exists()
                if had_db:
                    shutil.copy2(db_target, bak_db)
                try:
                    shutil.copy2(db_extracted, db_target)
                    if had_db and bak_db.exists():
                        bak_db.unlink()
                except Exception:
                    if had_db and bak_db.exists():
                        shutil.copy2(bak_db, db_target)
                        bak_db.unlink()
                    return False

            config_target = self._config_dir()
            config_extracted = tmp_dest / "config"
            if config_extracted.exists():
                config_target.parent.mkdir(parents=True, exist_ok=True)
                for item in config_extracted.rglob("*"):
                    if item.is_file():
                        rel = item.relative_to(config_extracted)
                        dest_file = config_target / rel
                        dest_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, dest_file)

        return True

    def uninstall(self, clean_data: bool = False, settings: Any = None) -> List[str]:
        if settings is not None:
            self.settings = settings

        app_data = self._app_data_dir()
        removed: List[str] = []

        cache = self._cache_dir()
        if cache.exists():
            for child in cache.rglob("*"):
                if child.is_file():
                    removed.append(str(child))
            shutil.rmtree(cache, ignore_errors=True)
            removed.append(str(cache))

        if clean_data:
            db = self._db_path()
            if db.exists():
                db.unlink()
                removed.append(str(db))

            config = self._config_dir()
            if config.exists():
                for child in config.rglob("*"):
                    if child.is_file():
                        removed.append(str(child))
                shutil.rmtree(config, ignore_errors=True)
                removed.append(str(config))

        return removed

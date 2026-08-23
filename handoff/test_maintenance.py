"""Unit tests for handoff.maintenance (MaintenanceManager, backups, checksum verification, rollback)."""
from __future__ import annotations

import json
import os
import shutil
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from handoff.maintenance import MaintenanceManager


class _Settings:
    def __init__(self, data_dir: Path, db_path: Path, config_dir: Path, cache_dir: Path) -> None:
        self.DATA_DIR = data_dir
        self.DB_PATH = db_path
        self.CONFIG_DIR = config_dir
        self.CACHE_DIR = cache_dir


class BaseMaintenanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="handoff-maint-test-"))
        self.app_data = self.tmp / "app_data"
        self.app_data.mkdir()
        self.config_dir = self.app_data / "config"
        self.config_dir.mkdir()
        self.cache_dir = self.app_data / "cache"
        self.cache_dir.mkdir()
        self.db_path = self.app_data / "handoff.db"
        self.db_path.write_text("test-database-content", encoding="utf-8")

        self.external = self.tmp / "external"
        self.external.mkdir()
        self.external_file = self.external / "workspace.txt"
        self.external_file.write_text("do not delete\n", encoding="utf-8")

        self.settings = _Settings(
            data_dir=self.app_data,
            db_path=self.db_path,
            config_dir=self.config_dir,
            cache_dir=self.cache_dir,
        )
        self.manager = MaintenanceManager(self.settings)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_config(self, name: str, contents: str) -> Path:
        target = self.config_dir / name
        target.write_text(contents, encoding="utf-8")
        return target

    def _external_exists(self) -> bool:
        return self.external_file.exists() and "do not delete" in self.external_file.read_text(encoding="utf-8")


class TestBackup(BaseMaintenanceTest):
    def test_create_backup_with_manifest(self) -> None:
        backup = self.tmp / "backup.tar.gz"
        result = self.manager.create_backup(backup)

        self.assertEqual(result, backup)
        self.assertTrue(backup.exists())

        with tarfile.open(backup, "r:gz") as tar:
            names = tar.getnames()
        self.assertIn("backup_manifest.json", names)
        self.assertIn("handoff.db", names)

    def test_zip_backup_supported(self) -> None:
        backup = self.tmp / "backup.zip"
        self.manager.create_backup(backup)
        self.assertTrue(backup.exists())
        with zipfile.ZipFile(backup) as archive:
            self.assertIn("backup_manifest.json", archive.namelist())


class TestRestore(BaseMaintenanceTest):
    def test_successful_restore_and_integrity(self) -> None:
        self._write_config("settings.json", "old-config")
        self.db_path.write_text("original-db", encoding="utf-8")

        backup = self.tmp / "backup.tar.gz"
        self.manager.create_backup(backup)

        self.db_path.write_text("changed-db", encoding="utf-8")
        self._write_config("settings.json", "changed-config")

        ok = self.manager.restore_backup(backup)
        self.assertTrue(ok)
        self.assertEqual(self.db_path.read_text(encoding="utf-8"), "original-db")
        self.assertEqual((self.config_dir / "settings.json").read_text(encoding="utf-8"), "old-config")

    def test_missing_backup_returns_false(self) -> None:
        ok = self.manager.restore_backup(self.tmp / "nope.tar.gz")
        self.assertFalse(ok)

    def test_corrupted_backup_triggers_rollback(self) -> None:
        self.db_path.write_text("original-db", encoding="utf-8")
        backup = self.tmp / "backup.tar.gz"
        self.manager.create_backup(backup)

        # Corrupt the archive by appending garbage bytes
        with open(backup, "ab") as handle:
            handle.write(b"corrupted-garbage")

        self.db_path.write_text("changed-db", encoding="utf-8")
        ok = self.manager.restore_backup(backup)

        self.assertFalse(ok)


class TestUninstall(BaseMaintenanceTest):
    def test_uninstall_removes_cache_and_keeps_external(self) -> None:
        (self.cache_dir / "temp.txt").write_text("junk", encoding="utf-8")

        removed = self.manager.uninstall(clean_data=False)

        self.assertFalse(self.cache_dir.exists())
        self.assertTrue(self.db_path.exists())
        self.assertTrue(self._external_exists())
        self.assertIn(str(self.cache_dir / "temp.txt"), removed)

    def test_uninstall_clean_data_removes_db_and_config(self) -> None:
        self._write_config("settings.json", "old")

        removed = self.manager.uninstall(clean_data=True)

        self.assertFalse(self.db_path.exists())
        self.assertFalse(self.config_dir.exists())
        self.assertIn(str(self.db_path), removed)
        self.assertIn(str(self.config_dir), removed)

    def test_uninstall_does_not_touch_external_paths(self) -> None:
        self._write_config("settings.json", "old")
        self.manager.uninstall(clean_data=True)
        self.assertTrue(self._external_exists())


if __name__ == "__main__":
    unittest.main()

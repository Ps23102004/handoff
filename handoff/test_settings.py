"""Unit tests for handoff directory resolution and settings handling."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from handoff import appdirs, settings


class TestAppDirs(unittest.TestCase):
    """Tests for cross-platform directory resolution and overrides."""

    def setUp(self) -> None:
        self._saved = {key: os.environ.get(key) for key in (
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "HANDOFF_DATA_DIR",
            "HANDOFF_CONFIG_DIR",
            "HANDOFF_CACHE_DIR",
            "HANDOFF_EPHEMERAL",
            "APPDATA",
            "LOCALAPPDATA",
        )}
        for key in self._saved:
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_default_paths_are_absolute(self) -> None:
        self.assertTrue(appdirs.data_dir().is_absolute())
        self.assertTrue(appdirs.config_dir().is_absolute())
        self.assertTrue(appdirs.cache_dir().is_absolute())

    def test_xdg_overrides(self) -> None:
        os.environ["XDG_DATA_HOME"] = "/tmp/xdg-data"
        os.environ["XDG_CONFIG_HOME"] = "/tmp/xdg-config"
        os.environ["XDG_CACHE_HOME"] = "/tmp/xdg-cache"
        self.assertEqual(appdirs.data_dir(), Path("/tmp/xdg-data/handoff"))
        self.assertEqual(appdirs.config_dir(), Path("/tmp/xdg-config/handoff"))
        self.assertEqual(appdirs.cache_dir(), Path("/tmp/xdg-cache/handoff"))

    def test_explicit_env_overrides(self) -> None:
        os.environ["HANDOFF_DATA_DIR"] = "/tmp/ho-data"
        os.environ["HANDOFF_CONFIG_DIR"] = "/tmp/ho-config"
        os.environ["HANDOFF_CACHE_DIR"] = "/tmp/ho-cache"
        self.assertEqual(appdirs.data_dir(), Path("/tmp/ho-data"))
        self.assertEqual(appdirs.config_dir(), Path("/tmp/ho-config"))
        self.assertEqual(appdirs.cache_dir(), Path("/tmp/ho-cache"))

    def test_windows_platform_defaults(self) -> None:
        from unittest import mock
        os.environ["APPDATA"] = "/tmp/win-roaming"
        os.environ["LOCALAPPDATA"] = "/tmp/win-local"
        with mock.patch("sys.platform", "win32"):
            self.assertEqual(appdirs.data_dir(), Path("/tmp/win-roaming/handoff"))
            self.assertEqual(appdirs.config_dir(), Path("/tmp/win-roaming/handoff"))
            self.assertEqual(appdirs.cache_dir(), Path("/tmp/win-local/handoff"))

    def test_macos_platform_defaults(self) -> None:
        from unittest import mock
        with mock.patch("sys.platform", "darwin"), mock.patch.object(Path, "home", return_value=Path("/tmp/fakehome")):
            self.assertEqual(appdirs.data_dir(), Path("/tmp/fakehome/Library/Application Support/handoff"))
            self.assertEqual(appdirs.config_dir(), Path("/tmp/fakehome/Library/Application Support/handoff"))
            self.assertEqual(appdirs.cache_dir(), Path("/tmp/fakehome/Library/Caches/handoff"))

    def test_ephemeral_mode(self) -> None:
        os.environ["HANDOFF_EPHEMERAL"] = "1"
        self.assertTrue(appdirs.is_ephemeral())
        self.assertTrue(appdirs.data_dir().is_absolute())
        self.assertTrue(appdirs.config_dir().is_absolute())
        self.assertTrue(appdirs.cache_dir().is_absolute())

    def test_ensure_dir_creates_and_returns_path(self) -> None:
        with tempfile.TemporaryDirectory() as base:
            target = Path(base) / "a" / "b" / "c"
            result = appdirs.ensure_dir(target, mode=0o700)
            self.assertTrue(result.is_dir())
            self.assertEqual(result, target)
            appdirs.ensure_dir(target)


class TestSettings(unittest.TestCase):
    """Tests for the Settings model, persistence and corruption recovery."""

    def setUp(self) -> None:
        self._saved = {
            key: os.environ.get(key)
            for key in ("HANDOFF_CONFIG_DIR", "HANDOFF_EPHEMERAL")
        }
        for key in self._saved:
            os.environ.pop(key, None)
        self._workdir = tempfile.mkdtemp()
        os.environ["HANDOFF_CONFIG_DIR"] = self._workdir

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self._workdir, ignore_errors=True)

    def test_defaults(self) -> None:
        s = settings.Settings()
        self.assertEqual(s.port, 8799)
        self.assertEqual(s.default_target, "generic")
        self.assertEqual(s.default_budget, 64000)
        self.assertEqual(s.retention_policy, "none")
        self.assertEqual(s.theme, "system")
        self.assertEqual(s.active_workspace_id, "default")
        self.assertEqual(s.provider_profiles, {})

    def test_round_trip_serialization(self) -> None:
        s = settings.Settings(
            port=9000,
            theme="dark",
            provider_profiles={"acme": {"endpoint": "https://example.com"}},
        )
        s.save()
        loaded = settings.Settings.load()
        self.assertEqual(loaded.port, 9000)
        self.assertEqual(loaded.theme, "dark")
        self.assertEqual(loaded.provider_profiles, {"acme": {"endpoint": "https://example.com"}})

    def test_atomic_save_writes_0600(self) -> None:
        s = settings.Settings(port=1234)
        s.save()
        path = Path(self._workdir) / "settings.json"
        self.assertTrue(path.exists())
        mode = os.stat(path).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        leftovers = [p.name for p in Path(self._workdir).iterdir() if p.name != "settings.json"]
        self.assertEqual(leftovers, [])

    def test_missing_file_returns_defaults(self) -> None:
        self.assertEqual(settings.Settings.load(), settings.Settings())

    def test_corrupted_file_recovery(self) -> None:
        path = Path(self._workdir) / "settings.json"
        path.write_text("{ this is not valid json", encoding="utf-8")
        loaded = settings.Settings.load()
        self.assertEqual(loaded, settings.Settings())
        self.assertTrue(
            (Path(self._workdir) / "settings.json.corrupt").exists(),
            "Corrupted file should be backed up as settings.json.corrupt",
        )

    def test_ephemeral_does_not_touch_disk(self) -> None:
        os.environ["HANDOFF_EPHEMERAL"] = "1"
        try:
            loaded = settings.Settings.load()
            self.assertEqual(loaded, settings.Settings())
            settings.Settings().save()
            self.assertFalse(
                (Path(self._workdir) / "settings.json").exists(),
                "Ephemeral mode must not write settings.json to the config dir",
            )
        finally:
            os.environ.pop("HANDOFF_EPHEMERAL", None)

    def test_rejects_raw_secret(self) -> None:
        s = settings.Settings()
        s.provider_profiles["acme"] = {"api_key": "sk-live-123"}
        with self.assertRaises(ValueError):
            s.save()

    def test_accepts_env_reference(self) -> None:
        s = settings.Settings()
        s.provider_profiles["acme"] = {"api_key": "env:ACME_API_KEY"}
        s.save()
        loaded = settings.Settings.load()
        self.assertEqual(
            loaded.provider_profiles,
            {"acme": {"api_key": "env:ACME_API_KEY"}},
        )

    def test_accepts_keychain_reference(self) -> None:
        s = settings.Settings()
        s.provider_profiles["acme"] = {"token": "keychain:acme-token"}
        s.save()
        loaded = settings.Settings.load()
        self.assertEqual(
            loaded.provider_profiles,
            {"acme": {"token": "keychain:acme-token"}},
        )


class TestSettingsFromDict(unittest.TestCase):
    """Tests for construction from arbitrary mappings."""

    def test_partial_data_fills_defaults(self) -> None:
        s = settings.Settings.from_dict({"port": 5000})
        self.assertEqual(s.port, 5000)
        self.assertEqual(s.default_target, "generic")

    def test_ignores_unknown_keys(self) -> None:
        s = settings.Settings.from_dict({"port": 5000, "bogus": 1})
        self.assertEqual(s.port, 5000)
        self.assertNotIn("bogus", s.to_dict())

    def test_non_dict_raises(self) -> None:
        with self.assertRaises(TypeError):
            settings.Settings.from_dict([1, 2, 3])


if __name__ == "__main__":
    unittest.main()

"""Unit tests for handoff.diagnostics (DiagnosticsCollector, privacy redactions, bundle export)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from handoff.diagnostics import DiagnosticsCollector


class DiagnosticsCollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collector = DiagnosticsCollector()
        self.tmp = tempfile.mkdtemp()

    def test_collect_platform_and_python_metadata(self) -> None:
        report = self.collector.collect()
        self.assertIn("platform", report)
        self.assertIn("system", report["platform"])
        self.assertIn("python", report)
        self.assertIn("version", report["python"])
        self.assertIn("storage", report)
        self.assertIn("free_bytes", report["storage"])

    def test_doctor_sanitization_removes_secrets(self) -> None:
        raw_doctor = {
            "auth": "Bearer secret_api_token_1234567890",
            "key": "sk-1234567890abcdef1234567890",
            "nested": {
                "password": "password=MySuperSecretPassword!",
            },
        }
        report = self.collector.collect(doctor_report=raw_doctor)
        sanitized = report["doctor"]
        self.assertNotIn("secret_api_token_1234567890", json.dumps(sanitized))
        self.assertNotIn("MySuperSecretPassword!", json.dumps(sanitized))
        self.assertIn("[REDACTED]", json.dumps(sanitized))

    def test_export_bundle_json(self) -> None:
        out = Path(self.tmp) / "diag.json"
        path = self.collector.export_bundle(out)
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("manifest", data)
        self.assertIn("diagnostics", data)

    def test_export_bundle_zip(self) -> None:
        import zipfile
        out = Path(self.tmp) / "diag.zip"
        path = self.collector.export_bundle(out)
        self.assertTrue(path.is_file())
        with zipfile.ZipFile(path, "r") as zf:
            self.assertIn("manifest.json", zf.namelist())
            self.assertIn("diagnostics.json", zf.namelist())

    def test_export_bundle_tar_gz(self) -> None:
        import tarfile
        out = Path(self.tmp) / "diag.tar.gz"
        path = self.collector.export_bundle(out)
        self.assertTrue(path.is_file())
        with tarfile.open(path, "r:gz") as tf:
            names = tf.getnames()
            self.assertIn("manifest.json", names)
            self.assertIn("diagnostics.json", names)

    def test_path_traversal_refused(self) -> None:
        bad_path = Path(self.tmp) / ".." / "outside.json"
        with self.assertRaises(ValueError):
            self.collector.export_bundle(bad_path)


if __name__ == "__main__":
    unittest.main()

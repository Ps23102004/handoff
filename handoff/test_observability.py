"""Unit tests for handoff.logging_local and handoff.telemetry."""
from __future__ import annotations

import os
import socket
import tempfile
import unittest
from unittest import mock

from handoff import logging_local, telemetry


class RedactionTests(unittest.TestCase):
    def test_redacts_bearer_token(self) -> None:
        text = "Authorization: Bearer abcdef1234567890.xyz"
        result = logging_local.redact_sensitive_text(text)
        self.assertNotIn("abcdef1234567890", result)
        self.assertIn("[REDACTED]", result)

    def test_redacts_openai_key(self) -> None:
        text = "key=sk-abc123DEF456ghi789JKL012"
        result = logging_local.redact_sensitive_text(text)
        self.assertNotIn("sk-abc123DEF456ghi789JKL012", result)
        self.assertIn("[REDACTED]", result)

    def test_redacts_api_key_assignment(self) -> None:
        text = "api_key=ABCD1234efgh5678"
        result = logging_local.redact_sensitive_text(text)
        self.assertNotIn("ABCD1234efgh5678", result)
        self.assertIn("[REDACTED]", result)

    def test_redacts_authorization_basic(self) -> None:
        text = "Authorization: Basic dXNlcjpwYXNz"
        result = logging_local.redact_sensitive_text(text)
        self.assertNotIn("dXNlcjpwYXNz", result)
        self.assertIn("[REDACTED]", result)

    def test_redacts_password(self) -> None:
        text = "password=S3cr3tP@ss!"
        result = logging_local.redact_sensitive_text(text)
        self.assertNotIn("S3cr3tP@ss!", result)
        self.assertIn("[REDACTED]", result)

    def test_redacts_private_path(self) -> None:
        text = "Reading /Users/parthsingh/Developer/handoff/config.yaml"
        result = logging_local.redact_sensitive_text(text)
        self.assertNotIn("parthsingh", result)
        self.assertIn("[REDACTED_PATH]", result)

    def test_redacts_etc_path(self) -> None:
        text = "Config at /etc/shadow"
        result = logging_local.redact_sensitive_text(text)
        self.assertIn("[REDACTED_PATH]", result)

    def test_non_sensitive_text_unchanged(self) -> None:
        text = "Processing stage complete successfully"
        result = logging_local.redact_sensitive_text(text)
        self.assertEqual(text, result)

    def test_empty_text(self) -> None:
        self.assertEqual("", logging_local.redact_sensitive_text(""))


class LocalLogRotationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()

    def test_writes_to_local_disk_only(self) -> None:
        logger = logging_local.LocalLogger(
            log_dir=self.tmp, max_bytes=1024, backup_count=2
        )
        logger.log_event("INFO", "init", "event one")
        self.assertTrue(logger.log_path.endswith(".log"))
        self.assertTrue(logger.log_path.startswith(self.tmp))
        logger.close()

    def test_rotation_enforces_file_size(self) -> None:
        logger = logging_local.LocalLogger(
            log_dir=self.tmp, max_bytes=512, backup_count=3
        )
        for _ in range(50):
            logger.log_event("INFO", "loop", "x" * 200)
        logger.close()

        log_files = sorted(f for f in os.listdir(self.tmp) if f.endswith(".log") or ".log." in f)
        self.assertGreaterEqual(len(log_files), 2)

    def test_sensitive_data_redacted_in_log(self) -> None:
        logger = logging_local.LocalLogger(
            log_dir=self.tmp, max_bytes=1024, backup_count=1
        )
        logger.log_event("INFO", "auth", "token sk-abc123DEF456ghi789JKL012")
        logger.close()

        with open(logger.log_path, encoding="utf-8") as fh:
            contents = fh.read()
        self.assertNotIn("sk-abc123DEF456ghi789JKL012", contents)
        self.assertIn("[REDACTED]", contents)


class TimelineTests(unittest.TestCase):
    def test_record_and_sequence(self) -> None:
        tl = telemetry.ExecutionTimeline(run_id="run-1")
        tl.record_event("start", duration_ms=10, tokens_in=100)
        tl.record_event("model", duration_ms=20, model_name="gpt-4", tokens_in=200, tokens_out=50)
        tl.record_event("end", duration_ms=5)

        events = tl.get_timeline("run-1")
        self.assertEqual(len(events), 3)
        for a, b in zip(events, events[1:]):
            self.assertLessEqual(a.timestamp, b.timestamp)
        self.assertEqual(events[1].model_name, "gpt-4")

    def test_summary_metrics(self) -> None:
        tl = telemetry.ExecutionTimeline(run_id="run-2")
        tl.record_event("a", duration_ms=100, tokens_in=10, tokens_out=5, memory_mb=128.0)
        tl.record_event("b", duration_ms=200, tokens_in=20, tokens_out=10, memory_mb=256.0)

        summary = tl.summary()
        self.assertEqual(summary["total_duration_ms"], 300)
        self.assertEqual(summary["peak_memory_mb"], 256.0)
        self.assertEqual(summary["total_tokens_in"], 30)
        self.assertEqual(summary["total_tokens_out"], 15)
        self.assertEqual(summary["event_count"], 2)
        self.assertIn("a", summary["stage_breakdown"])
        self.assertIn("b", summary["stage_breakdown"])
        self.assertEqual(summary["stage_breakdown"]["a"]["total_duration_ms"], 100)

    def test_get_timeline_wrong_run_id(self) -> None:
        tl = telemetry.ExecutionTimeline(run_id="run-3")
        tl.record_event("a", duration_ms=1)
        self.assertEqual(tl.get_timeline("other"), [])

    def test_clear(self) -> None:
        tl = telemetry.ExecutionTimeline(run_id="run-4")
        tl.record_event("a", duration_ms=1)
        tl.clear()
        self.assertEqual(tl.get_timeline("run-4"), [])


if __name__ == "__main__":
    unittest.main()

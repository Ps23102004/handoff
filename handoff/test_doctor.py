"""Unit tests for the doctor diagnostics and repository layer."""
from __future__ import annotations

import io
import json
import unittest
from unittest import mock

from handoff import cli, doctor
from handoff.repository import Repository
from handoff.store import Database


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(":memory:")
        self.repo = Repository(self.db)

    def tearDown(self) -> None:
        self.db.close()

    def test_default_workspace_created(self) -> None:
        workspaces = self.repo.list_workspaces()
        self.assertEqual(len(workspaces), 1)
        self.assertEqual(workspaces[0]["id"], "default")

    def test_source_retention_none_drops_raw_text(self) -> None:
        workspace = self.repo.create_workspace("ephemeral_ws", retention_policy="none")
        source = self.repo.record_source(
            workspace["id"],
            "chat.json",
            "chatgpt",
            "hash123",
            raw_text="secret transcript content",
        )
        self.assertIsNone(source["raw_text"])

    def test_source_retention_keep_persists_raw_text(self) -> None:
        workspace = self.repo.create_workspace("persisted_ws", retention_policy="keep")
        source = self.repo.record_source(
            workspace["id"],
            "chat.json",
            "chatgpt",
            "hash123",
            raw_text="persisted transcript content",
        )
        self.assertEqual(source["raw_text"], "persisted transcript content")

    def test_record_and_get_capsule(self) -> None:
        ws = self.repo.create_workspace("test_ws")
        run = self.repo.record_run(
            workspace_id=ws["id"],
            target="claude",
            budget=64000,
            status="completed",
            model_name="ornith:35b",
        )
        capsule = self.repo.record_capsule(
            run_id=run["id"],
            workspace_id=ws["id"],
            markdown_text="# Capsule Title\n\nContent",
            title="Capsule Title",
            goal="Test goal",
            savings_tokens=1200,
            edges=[{"fact_kind": "goal", "edge_hash": "e1", "confidence": 0.9}],
        )
        fetched = self.repo.get_capsule(capsule["id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["markdown_text"], "# Capsule Title\n\nContent")
        edges = self.repo.get_edges(capsule["id"])
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["fact_kind"], "goal")


class DoctorFormatTests(unittest.TestCase):
    def test_format_report_ok(self) -> None:
        report = {
            "ok": True,
            "checks": [
                {"check": "python_version", "ok": True, "details": {"version": "3.11"}},
                {"check": "ollama", "ok": False, "details": {"reachable": False}},
            ],
        }
        text = doctor.format_report(report)
        self.assertIn("HEALTHY", text)
        self.assertIn("python_version", text)
        self.assertIn("[WARN] ollama", text)

    def test_format_report_fail(self) -> None:
        report = {"ok": False, "checks": []}
        text = doctor.format_report(report)
        self.assertIn("ACTION REQUIRED", text)

    def test_redact_sensitive_env(self) -> None:
        env = {"OPENAI_API_KEY": "sk-super-secret-key-12345", "PATH": "/usr/bin"}
        redacted = doctor._redact_env(env)
        self.assertNotIn("sk-super-secret-key-12345", str(redacted))
        self.assertEqual(redacted["PATH"], "/usr/bin")


class DoctorDiagnosticsTests(unittest.TestCase):
    def test_diagnostics_online(self) -> None:
        fake_payload = json.dumps({"models": [{"name": "ornith:1.5-35b"}]}).encode("utf-8")
        fake_resp = io.BytesIO(fake_payload)
        fake_resp.__enter__ = lambda s: s
        fake_resp.__exit__ = lambda s, *a: None

        with mock.patch("socket.create_connection"), \
             mock.patch("urllib.request.urlopen", return_value=fake_resp):
            report = doctor.run_diagnostics(env={})

        ollama = next(c for c in report["checks"] if c["check"] == "ollama")
        self.assertTrue(ollama["ok"])
        self.assertIn("ornith:1.5-35b", ollama["details"]["models"])

    def test_diagnostics_offline(self) -> None:
        with mock.patch("socket.create_connection", side_effect=OSError("Connection refused")):
            report = doctor.run_diagnostics(env={})

        ollama = next(c for c in report["checks"] if c["check"] == "ollama")
        self.assertFalse(ollama["ok"])
        self.assertFalse(ollama["details"]["reachable"])


class CliDoctorTests(unittest.TestCase):
    def test_cli_doctor_text(self) -> None:
        with mock.patch.object(doctor, "run_diagnostics", return_value={"ok": True, "checks": []}):
            exit_code = cli.main(["doctor"])
        self.assertEqual(exit_code, 0)

    def test_cli_doctor_json(self) -> None:
        with mock.patch.object(doctor, "run_diagnostics", return_value={"ok": True, "checks": []}):
            exit_code = cli.main(["doctor", "--json"])
        self.assertEqual(exit_code, 0)

    def test_cli_doctor_fail_status(self) -> None:
        with mock.patch.object(doctor, "run_diagnostics", return_value={"ok": False, "checks": []}):
            exit_code = cli.main(["doctor"])
        self.assertEqual(exit_code, 1)


if __name__ == "__main__":
    unittest.main()

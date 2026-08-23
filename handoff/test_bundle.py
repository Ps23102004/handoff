"""Unit tests for handoff.bundle (versioned bundle roundtrip, security invariants, traversal defense)."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from handoff.bundle import (
    MAX_MEMBERS,
    MAX_UNCOMPRESSED_BYTES,
    BundleError,
    export_bundle,
    import_bundle,
    inspect_bundle,
)
from handoff.repository import Repository
from handoff.store import Database


class BundleRoundTripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        self.db = Database.new_in_memory()
        self.repo = Repository(self.db)

    def tearDown(self) -> None:
        self.db.close()
        self.tmp_dir.cleanup()

    def test_export_inspect_import_roundtrip(self) -> None:
        ws = self.repo.create_workspace("prod-incident", retention_policy="keep")
        source = self.repo.record_source(
            workspace_id=ws["id"],
            name="slack-log",
            source_type="slack",
            source_hash="abcd1234",
            raw_text="critical outage context",
        )
        run = self.repo.record_run(
            workspace_id=ws["id"],
            target="investigate",
            budget=72000,
            status="completed",
            source_id=source["id"],
            model_name="ornith:1.5-35b",
            duration_ms=1200,
            warnings=["context compressed"],
        )
        cap = self.repo.record_capsule(
            run_id=run["id"],
            workspace_id=ws["id"],
            markdown_text="# Root Cause Summary\nIssue fixed.",
            title="Outage Postmortem",
            goal="Resolve P0",
            savings_tokens=4500,
            edges=[
                {"fact_kind": "decision", "edge_hash": "e1", "excerpt_text": "reverted deployment", "confidence": 0.99, "chunk_index": 0}
            ],
        )

        bundle_file = self.root / "incident.handoff"
        export_bundle(ws["id"], bundle_file, repo=self.repo, include_raw_text=True)
        self.assertTrue(bundle_file.is_file())

        # Inspect
        manifest = inspect_bundle(bundle_file)
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["sources_count"], 1)
        self.assertEqual(manifest["runs_count"], 1)
        self.assertEqual(manifest["capsules_count"], 1)

        # Import into fresh repository
        fresh_db = Database.new_in_memory()
        fresh_repo = Repository(fresh_db)
        imported_ws = import_bundle(bundle_file, repo=fresh_repo, name_override="restored-incident")

        self.assertEqual(imported_ws["name"], "restored-incident")
        self.assertEqual(imported_ws["retention_policy"], "keep")

        sources = fresh_repo.list_sources(imported_ws["id"])
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["name"], "slack-log")
        self.assertEqual(sources[0]["raw_text"], "critical outage context")

        runs = fresh_repo.list_runs(imported_ws["id"])
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["target"], "investigate")
        self.assertEqual(runs[0]["model_name"], "ornith:1.5-35b")

        caps = fresh_repo.list_capsules(imported_ws["id"])
        self.assertEqual(len(caps), 1)
        self.assertEqual(caps[0]["title"], "Outage Postmortem")
        self.assertEqual(caps[0]["savings_tokens"], 4500)

        edges = fresh_repo.get_edges(caps[0]["id"])
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["fact_kind"], "decision")
        self.assertEqual(edges[0]["excerpt_text"], "reverted deployment")

        fresh_db.close()


class BundleSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _create_bad_zip(self, name: str, entries: dict[str, str | bytes]) -> Path:
        p = self.root / name
        with zipfile.ZipFile(p, "w") as zf:
            for fname, content in entries.items():
                if isinstance(content, str):
                    zf.writestr(fname, content)
                else:
                    zf.writestr(fname, content)
        return p

    def test_path_traversal_rejected(self) -> None:
        p = self._create_bad_zip(
            "traversal.handoff",
            {"manifest.json": '{"version": 1}', "../../../evil.txt": "payload"},
        )
        with self.assertRaises(BundleError) as ctx:
            inspect_bundle(p)
        self.assertIn("traversal", str(ctx.exception).lower())

    def test_absolute_path_rejected(self) -> None:
        p = self._create_bad_zip(
            "abs.handoff",
            {"manifest.json": '{"version": 1}', "/etc/passwd": "root:x:0:0"},
        )
        with self.assertRaises(BundleError) as ctx:
            inspect_bundle(p)
        self.assertIn("absolute path", str(ctx.exception).lower())

    def test_unsupported_version_refused(self) -> None:
        p = self._create_bad_zip(
            "v99.handoff",
            {"manifest.json": '{"version": 99}'},
        )
        with self.assertRaises(BundleError) as ctx:
            inspect_bundle(p)
        self.assertIn("unsupported bundle version", str(ctx.exception).lower())

    def test_too_many_members_rejected(self) -> None:
        p = self.root / "many.handoff"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("manifest.json", '{"version": 1}')
            for i in range(MAX_MEMBERS + 10):
                zf.writestr(f"file_{i}.txt", "data")
        with self.assertRaises(BundleError) as ctx:
            inspect_bundle(p)
        self.assertIn("exceeding limit", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()

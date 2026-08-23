"""Unit tests for SQLite storage, migrations, cascades, and backup/restore."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from handoff.migrations import MigrationError, apply_migrations, LATEST_VERSION
from handoff.store import Database


class MigrationsTest(unittest.TestCase):
    def test_initial_schema_creates_tables(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            apply_migrations(conn)
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for expected in (
                "workspaces",
                "sources",
                "runs",
                "capsules",
                "evidence_edges",
                "_schema_migrations",
            ):
                self.assertIn(expected, tables)
        finally:
            conn.close()

    def test_migration_tracked(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            apply_migrations(conn)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT version, name, applied_at FROM _schema_migrations"
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["version"], LATEST_VERSION)
            self.assertEqual(row["name"], "0001_initial")
            self.assertGreater(row["applied_at"], 0)
        finally:
            conn.close()

    def test_idempotent_migrations(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            apply_migrations(conn)
            apply_migrations(conn)
            count = conn.execute("SELECT COUNT(*) FROM _schema_migrations").fetchone()[0]
            self.assertEqual(count, 1)
        finally:
            conn.close()

    def test_newer_schema_refused(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute(
                """
                CREATE TABLE _schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO _schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (LATEST_VERSION + 1, "0999_future", 1234567890),
            )
            conn.commit()
            with self.assertRaises(MigrationError):
                apply_migrations(conn)
        finally:
            conn.close()


class ForeignKeysTest(unittest.TestCase):
    def test_cascade_deletion(self) -> None:
        with Database(":memory:") as db:
            db.execute(
                "INSERT INTO workspaces (id, name, created_at, updated_at, retention_policy) VALUES (?, ?, ?, ?, ?)",
                ("ws1", "Main Workspace", 100, 100, "none"),
            )
            db.execute(
                "INSERT INTO sources (id, workspace_id, name, source_type, source_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("s1", "ws1", "chat.json", "chatgpt", "sha256_1", 101),
            )
            db.execute(
                "INSERT INTO runs (id, workspace_id, source_id, target, budget, status, model_name, duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("r1", "ws1", "s1", "generic", 64000, "completed", "gemma4:e4b", 1200, 102),
            )
            db.execute(
                "INSERT INTO capsules (id, run_id, workspace_id, version, title, goal, markdown_text, savings_tokens, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("c1", "r1", "ws1", 1, "Capsule 1", "Goal", "Markdown text", 500, 103),
            )
            db.execute(
                "INSERT INTO evidence_edges (id, capsule_id, fact_kind, edge_hash, excerpt_text, confidence, chunk_index) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("e1", "c1", "goal", "hash_e1", "Excerpt text", 0.95, 0),
            )
            db.commit()

            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM sources")[0], 1)
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM runs")[0], 1)
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM capsules")[0], 1)
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM evidence_edges")[0], 1)

            db.execute("DELETE FROM workspaces WHERE id = ?", ("ws1",))
            db.commit()

            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM sources")[0], 0)
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM runs")[0], 0)
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM capsules")[0], 0)
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM evidence_edges")[0], 0)


class BackupRestoreTest(unittest.TestCase):
    def test_backup_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "source.db"
            backup_path = Path(tmpdir) / "backup.db"

            with Database(db_path) as db:
                db.execute(
                    "INSERT INTO workspaces (id, name, created_at, updated_at, retention_policy) VALUES (?, ?, ?, ?, ?)",
                    ("ws1", "Workspace 1", 10, 10, "none"),
                )
                db.commit()
                db.backup(backup_path)

            self.assertTrue(backup_path.is_file())

            # Verify backup DB content
            with Database(backup_path) as backup_db:
                self.assertEqual(backup_db.fetchone("SELECT COUNT(*) FROM workspaces")[0], 1)

            # Restore into new database
            restore_target = Path(tmpdir) / "restored.db"
            with Database(restore_target) as restored_db:
                self.assertEqual(restored_db.fetchone("SELECT COUNT(*) FROM workspaces")[0], 0)
                restored_db.restore(backup_path)
                self.assertEqual(restored_db.fetchone("SELECT COUNT(*) FROM workspaces")[0], 1)


class EphemeralTest(unittest.TestCase):
    def test_in_memory_database(self) -> None:
        with Database(":memory:") as db:
            self.assertTrue(db._is_memory)
            self.assertEqual(db._path, ":memory:")
            db.execute(
                "INSERT INTO workspaces (id, name, created_at, updated_at, retention_policy) VALUES (?, ?, ?, ?, ?)",
                ("ws_mem", "Memory WS", 1, 1, "none"),
            )
            db.commit()
            self.assertEqual(db.fetchone("SELECT COUNT(*) FROM workspaces")[0], 1)


if __name__ == "__main__":
    unittest.main()

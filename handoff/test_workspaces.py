"""Unit tests for WorkspaceManager, HistoryManager, search, and cascading deletes."""
from __future__ import annotations

import unittest

from handoff.history import HistoryManager
from handoff.repository import Repository
from handoff.store import Database
from handoff.workspaces import WorkspaceManager


class _BaseTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Database.new_in_memory()
        self.repository = Repository(self.database)
        self.workspaces = WorkspaceManager(self.repository, self.database)
        self.history = HistoryManager(self.repository, self.database)

    def tearDown(self) -> None:
        self.database.close()


class WorkspaceCreationTest(_BaseTestCase):
    def test_create_and_get_workspace(self) -> None:
        workspace = self.workspaces.create_workspace("alpha")
        self.assertIn("id", workspace)
        self.assertEqual(workspace["name"], "alpha")
        self.assertEqual(workspace["retention_policy"], "none")
        self.assertFalse(workspace["is_archived"])

        fetched = self.workspaces.get_workspace(workspace["id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["id"], workspace["id"])

    def test_get_missing_workspace_returns_none(self) -> None:
        self.assertIsNone(self.workspaces.get_workspace("does-not-exist"))

    def test_list_workspaces(self) -> None:
        a = self.workspaces.create_workspace("a")
        b = self.workspaces.create_workspace("b")
        ids = {w["id"] for w in self.workspaces.list_workspaces()}
        self.assertIn(a["id"], ids)
        self.assertIn(b["id"], ids)

    def test_update_workspace(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        updated = self.workspaces.update_workspace(
            workspace["id"],
            name="beta",
            retention_policy="keep",
        )
        self.assertEqual(updated["name"], "beta")
        self.assertEqual(updated["retention_policy"], "keep")

    def test_archive_workspace(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        self.workspaces.update_workspace(workspace["id"], is_archived=True)
        listed = self.workspaces.list_workspaces(include_archived=False)
        self.assertNotIn(workspace["id"], {w["id"] for w in listed})
        listed_all = self.workspaces.list_workspaces(include_archived=True)
        self.assertIn(workspace["id"], {w["id"] for w in listed_all})


class WorkspaceDeletionTest(_BaseTestCase):
    def test_cascading_deletion(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        source = self.workspaces.add_source(
            workspace["id"],
            "src",
            "github",
            "content",
        )
        run = self.history.record_run(
            workspace_id=workspace["id"],
            target="t",
            budget=100,
            status="success",
            model_name="m1",
            duration_ms=500,
            source_id=source["id"],
            capsule_text="capsule",
            title="cap",
            goal="g",
            savings_tokens=10,
        )

        self.assertTrue(self.workspaces.delete_workspace(workspace["id"]))
        self.assertIsNone(self.workspaces.get_workspace(workspace["id"]))
        self.assertIsNone(self.history.get_run(run["id"]))
        self.assertEqual(self.workspaces.list_sources(workspace["id"]), [])

    def test_delete_missing_workspace_returns_false(self) -> None:
        self.assertFalse(self.workspaces.delete_workspace("nope"))


class RetentionPolicyTest(_BaseTestCase):
    def test_none_retention_does_not_store_raw_text(self) -> None:
        workspace = self.workspaces.create_workspace("a", retention_policy="none")
        source = self.workspaces.add_source(
            workspace["id"],
            "src",
            "github",
            "secret-content",
        )
        self.assertIsNone(source.get("raw_text"))

    def test_keep_retention_stores_raw_text(self) -> None:
        workspace = self.workspaces.create_workspace("a", retention_policy="keep")
        source = self.workspaces.add_source(
            workspace["id"],
            "src",
            "github",
            "secret-content",
        )
        self.assertEqual(source.get("raw_text"), "secret-content")


class SearchTest(_BaseTestCase):
    def test_search_workspaces(self) -> None:
        self.workspaces.create_workspace("kubernetes")
        self.workspaces.create_workspace("weather")
        results = self.workspaces.search_workspaces("kube")
        self.assertEqual(len(results), 1)
        self.assertIn("kubernetes", results[0]["name"])

    def test_search_sources(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        self.workspaces.add_source(
            workspace["id"],
            "my-repo",
            "github",
            "content",
        )
        results = self.workspaces.search_workspaces("my-repo")
        self.assertEqual(len(results), 1)
        self.assertIn(workspace["id"], {w["id"] for w in results})

    def test_search_capsule_titles_and_goals(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        self.history.record_run(
            workspace_id=workspace["id"],
            target="t",
            budget=100,
            status="success",
            capsule_text="x",
            title="deployment",
            goal="ship it",
        )
        by_title = self.workspaces.search_workspaces("deployment")
        self.assertEqual(len(by_title), 1)
        by_goal = self.workspaces.search_workspaces("ship it")
        self.assertEqual(len(by_goal), 1)


class HistoryTest(_BaseTestCase):
    def _record(self, workspace_id: str, model: str) -> None:
        self.history.record_run(
            workspace_id=workspace_id,
            target="t",
            budget=100,
            status="success",
            model_name=model,
            duration_ms=200,
            savings_tokens=5,
        )

    def test_record_and_get_run(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        run = self.history.record_run(
            workspace_id=workspace["id"],
            target="t",
            budget=100,
            status="success",
        )
        self.assertIn("id", run)
        fetched = self.history.get_run(run["id"])
        self.assertIsNotNone(fetched)
        self.assertIsNone(self.history.get_run("nope"))

    def test_pagination(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        for _ in range(5):
            self._record(workspace["id"], "m")
        page = self.history.list_runs(workspace["id"], limit=2, offset=0)
        self.assertEqual(len(page), 2)
        page2 = self.history.list_runs(workspace["id"], limit=2, offset=2)
        self.assertEqual(len(page2), 2)
        self.assertNotEqual({r["id"] for r in page}, {r["id"] for r in page2})

    def test_workspace_stats(self) -> None:
        workspace = self.workspaces.create_workspace("a")
        self._record(workspace["id"], "m1")
        self._record(workspace["id"], "m2")
        self._record(workspace["id"], "m1")
        stats = self.history.get_workspace_stats(workspace["id"])
        self.assertEqual(stats["total_runs"], 3)
        self.assertEqual(stats["total_savings_tokens"], 15)
        self.assertEqual(stats["avg_duration_ms"], 200)
        self.assertEqual(set(stats["models_used"]), {"m1", "m2"})


if __name__ == "__main__":
    unittest.main()

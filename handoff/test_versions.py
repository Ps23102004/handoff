"""Unit tests for handoff.diff and handoff.versions."""
from __future__ import annotations

import unittest

from handoff.diff import compute_diff_stats, compute_line_diff, compute_section_diff
from handoff.versions import CapsuleVersion, ConflictError, VersionJournal


class LineDiffTests(unittest.TestCase):
    def test_identical_text_has_no_changes(self):
        text = "line one\nline two\nline three"
        diff = compute_line_diff(text, text)
        self.assertTrue(all(op["type"] == "context" for op in diff))

        stats = compute_diff_stats(text, text)
        self.assertEqual(stats, {"additions": 0, "deletions": 0, "total_changes": 0})

    def test_addition_and_deletion(self):
        old = "a\nb\nc"
        new = "a\nx\nc\nd"
        diff = compute_line_diff(old, new)
        types = [op["type"] for op in diff]
        self.assertIn("add", types)
        self.assertIn("del", types)
        self.assertIn("context", types)

        stats = compute_diff_stats(old, new)
        self.assertGreater(stats["additions"], 0)
        self.assertGreater(stats["deletions"], 0)
        self.assertEqual(stats["total_changes"], stats["additions"] + stats["deletions"])

    def test_line_numbers_populated(self):
        old = "first\nsecond\nthird"
        new = "first\nSECOND\nthird"
        diff = compute_line_diff(old, new)
        for op in diff:
            if op["type"] == "context":
                self.assertIsNotNone(op["line_no_old"])
                self.assertIsNotNone(op["line_no_new"])
            elif op["type"] == "del":
                self.assertIsNotNone(op["line_no_old"])
                self.assertIsNone(op["line_no_new"])
            elif op["type"] == "add":
                self.assertIsNone(op["line_no_old"])
                self.assertIsNotNone(op["line_no_new"])

    def test_section_diff_detects_added_header(self):
        old = "# Title\nbody\n"
        new = "# Title\nbody\n\n## Details\nmore\n"
        section_diff = compute_section_diff(old, new)
        headers = [op["header"] for op in section_diff]
        self.assertIn("## Details", headers)
        self.assertTrue(any(op["type"] == "add" for op in section_diff))


class VersionJournalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.journal = VersionJournal()
        self.capsule = "capsule-1"

    def _commit(self, content: str, change_note: str = "") -> CapsuleVersion:
        return self.journal.commit_version(
            capsule_id=self.capsule,
            new_content=content,
            title="Task",
            goal="Finish task",
            change_note=change_note,
        )

    def test_version_numbering(self):
        v1 = self._commit("content 1")
        v2 = self._commit("content 2")
        v3 = self._commit("content 3")

        self.assertEqual(v1.version_number, 1)
        self.assertEqual(v2.version_number, 2)
        self.assertEqual(v3.version_number, 3)
        self.assertIsNone(v1.parent_hash)
        self.assertIsNotNone(v2.parent_hash)
        self.assertEqual(v2.parent_hash, v1.hash())

    def test_list_versions_chronological(self):
        self._commit("c1")
        self._commit("c2")
        self._commit("c3")
        versions = self.journal.list_versions(self.capsule)
        self.assertEqual([v.version_number for v in versions], [1, 2, 3])

    def test_get_version(self):
        self._commit("c1")
        self._commit("c2")
        self.assertEqual(self.journal.get_version(self.capsule, 2).content, "c2")
        self.assertIsNone(self.journal.get_version(self.capsule, 99))

    def test_undo_and_redo(self):
        self._commit("c1")
        self._commit("c2")
        self._commit("c3")

        current = self.journal.undo(self.capsule)
        self.assertIsNotNone(current)
        self.assertEqual(current.content, "c2")
        self.assertEqual(current.version_number, 2)

        current = self.journal.undo(self.capsule)
        self.assertEqual(current.content, "c1")

        current = self.journal.redo(self.capsule)
        self.assertEqual(current.content, "c2")

    def test_stale_write_detected(self):
        self._commit("c1")
        self._commit("c2")

        with self.assertRaises(ConflictError):
            self.journal.commit_version(
                capsule_id=self.capsule,
                new_content="c3 stale",
                base_version=1,
            )

    def test_valid_base_version_allowed(self):
        self._commit("c1")
        self._commit("c2")

        v3 = self.journal.commit_version(
            capsule_id=self.capsule,
            new_content="c3",
            base_version=2,
        )
        self.assertEqual(v3.version_number, 3)

    def test_redo_invalidated_by_new_commit(self):
        self._commit("c1")
        self._commit("c2")
        self.journal.undo(self.capsule)
        self._commit("c3 new")
        current = self.journal.redo(self.capsule)
        self.assertEqual(current.content, "c3 new")

    def test_compare_versions(self):
        self._commit("line1\nline2\nline3")
        self._commit("line1\nCHANGED\nline3")

        comparison = self.journal.compare_versions(self.capsule, 1, 2)
        self.assertEqual(comparison["old_version"], 1)
        self.assertEqual(comparison["new_version"], 2)
        self.assertEqual(comparison["stats"]["additions"], 1)
        self.assertEqual(comparison["stats"]["deletions"], 1)
        self.assertGreater(len(comparison["line_diff"]), 0)


class CapsuleVersionUnitTests(unittest.TestCase):
    def test_hash_changes_with_content(self):
        v1 = CapsuleVersion(
            version_number=1,
            content="a",
            title="t",
            goal="g",
            created_at=1000,
        )
        v2 = CapsuleVersion(
            version_number=1,
            content="b",
            title="t",
            goal="g",
            created_at=1000,
        )
        self.assertNotEqual(v1.hash(), v2.hash())


if __name__ == "__main__":
    unittest.main()

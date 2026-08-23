"""Unit tests for handoff.queue (JobQueue, lease timeouts, dead worker recovery)."""
from __future__ import annotations

import threading
import time
import unittest

from handoff.queue import JobQueue, QueueJob


class JobQueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = JobQueue(":memory:")

    def tearDown(self) -> None:
        self.queue.close()

    def _enqueue(self, workspace_id: str = "ws1", task_type: str = "test", payload: dict | None = None, max_attempts: int = 3) -> QueueJob:
        return self.queue.enqueue(workspace_id, task_type, payload or {}, max_attempts)

    def test_enqueue_returns_queued_job(self) -> None:
        job = self._enqueue()
        self.assertIsInstance(job, QueueJob)
        self.assertEqual(job.status, "queued")
        self.assertEqual(job.attempts, 0)
        self.assertEqual(job.max_attempts, 3)
        self.assertIsNone(job.locked_at)
        self.assertIsNone(job.locked_by)

    def test_enqueue_complete_workflow(self) -> None:
        job = self._enqueue()
        claimed = self.queue.dequeue("worker-1")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.id, job.id)
        self.assertEqual(claimed.status, "running")
        self.assertEqual(claimed.locked_by, "worker-1")

        self.queue.complete(claimed.id, "worker-1")
        done = self.queue.get_job(claimed.id)
        self.assertIsNotNone(done)
        self.assertEqual(done.status, "completed")
        self.assertIsNone(done.locked_by)

    def test_dequeue_returns_none_when_empty(self) -> None:
        self.assertIsNone(self.queue.dequeue("worker-1"))

    def test_oldest_first_fifo(self) -> None:
        first = self._enqueue()
        second = self._enqueue()
        claimed = self.queue.dequeue("worker-1")
        self.assertEqual(claimed.id, first.id)
        claimed2 = self.queue.dequeue("worker-1")
        self.assertEqual(claimed2.id, second.id)

    def test_lease_timeout_recovery(self) -> None:
        job = self._enqueue()
        claimed = self.queue.dequeue("worker-1", lease_timeout_sec=1)
        self.assertIsNotNone(claimed)
        time.sleep(1.1)
        claimed2 = self.queue.dequeue("worker-2", lease_timeout_sec=1)
        self.assertIsNotNone(claimed2)
        self.assertEqual(claimed2.id, job.id)
        self.assertEqual(claimed2.locked_by, "worker-2")

    def test_heartbeat_prevents_recovery(self) -> None:
        job = self._enqueue()
        claimed = self.queue.dequeue("worker-1", lease_timeout_sec=2)
        self.assertIsNotNone(claimed)
        for _ in range(3):
            time.sleep(0.5)
            self.queue.heartbeat(claimed.id, "worker-1")
        claimed2 = self.queue.dequeue("worker-2", lease_timeout_sec=2)
        self.assertIsNone(claimed2, "active worker lease should not be reclaimed")

    def test_fail_retries_until_max_attempts(self) -> None:
        job = self._enqueue(max_attempts=3)
        for i in range(2):
            claimed = self.queue.dequeue("worker-1")
            self.assertIsNotNone(claimed)
            self.queue.fail(claimed.id, "worker-1", "boom", retry=True)
            status = self.queue.get_job(claimed.id).status
            self.assertEqual(status, "queued", f"attempt {i + 1} should be retried")
        claimed = self.queue.dequeue("worker-1")
        self.assertIsNotNone(claimed)
        self.queue.fail(claimed.id, "worker-1", "final boom", retry=True)
        done = self.queue.get_job(claimed.id)
        self.assertEqual(done.status, "failed")
        self.assertEqual(done.attempts, 3)
        self.assertEqual(done.error_message, "final boom")

    def test_fail_no_retry_when_disabled(self) -> None:
        job = self._enqueue(max_attempts=3)
        claimed = self.queue.dequeue("worker-1")
        self.queue.fail(claimed.id, "worker-1", "boom", retry=False)
        done = self.queue.get_job(claimed.id)
        self.assertEqual(done.status, "failed")
        self.assertEqual(done.attempts, 1)

    def test_cancel(self) -> None:
        job = self._enqueue()
        self.queue.cancel(job.id)
        done = self.queue.get_job(job.id)
        self.assertEqual(done.status, "cancelled")
        claimed = self.queue.dequeue("worker-1")
        self.assertIsNone(claimed)

    def test_cancel_running_job(self) -> None:
        job = self._enqueue()
        claimed = self.queue.dequeue("worker-1")
        self.queue.cancel(claimed.id)
        done = self.queue.get_job(claimed.id)
        self.assertEqual(done.status, "cancelled")
        self.assertIsNone(done.locked_by)

    def test_list_jobs_filters(self) -> None:
        a = self._enqueue(workspace_id="ws-a")
        b = self._enqueue(workspace_id="ws-b")
        c = self._enqueue(workspace_id="ws-a")
        self.queue.cancel(c.id)

        all_jobs = self.queue.list_jobs()
        self.assertEqual(len(all_jobs), 3)

        ws_a = self.queue.list_jobs(workspace_id="ws-a")
        self.assertEqual({j.id for j in ws_a}, {a.id, c.id})

        cancelled = self.queue.list_jobs(status="cancelled")
        self.assertEqual(len(cancelled), 1)
        self.assertEqual(cancelled[0].id, c.id)

    def test_concurrent_workers_no_double_claim(self) -> None:
        job = self._enqueue()
        claims: list = []
        errors: list = []

        def worker() -> None:
            claimed = self.queue.dequeue("worker")
            if claimed is not None:
                claims.append(claimed.id)
                time.sleep(0.1)
            else:
                errors.append("no claim")

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(claims), 1, "exactly one worker should claim the job")
        self.assertEqual(claims[0], job.id)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for handoff.lifecycle (DaemonManager, stale PID detection, port conflicts)."""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from handoff.lifecycle import DaemonManager


def _free_port(host: str = "127.0.0.1") -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


class StatusWhenStoppedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.pid_path = Path(self.tmp) / "daemon.pid"
        self.manager = DaemonManager(self.pid_path)

    def tearDown(self) -> None:
        if self.pid_path.exists():
            self.pid_path.unlink()

    def test_stopped_when_no_pid_file(self) -> None:
        status = self.manager.get_status()
        self.assertEqual(status["status"], "stopped")


class StartDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.pid_path = Path(self.tmp) / "daemon.pid"
        self.manager = DaemonManager(self.pid_path)
        self.port = _free_port()

    def tearDown(self) -> None:
        self.manager.stop(timeout_sec=1.0)
        if self.pid_path.exists():
            self.pid_path.unlink()

    def test_start_writes_pid_file(self) -> None:
        result = self.manager.start(port=self.port)
        self.assertEqual(result["status"], "running")
        self.assertTrue(self.pid_path.exists())
        self.assertEqual(int(self.pid_path.read_text().strip()), os.getpid())
        self.assertEqual(result["port"], self.port)

    def test_start_when_already_running_raises(self) -> None:
        self.manager.start(port=self.port)
        with self.assertRaises(RuntimeError) as ctx:
            self.manager.start(port=self.port)
        self.assertIn("Already running", str(ctx.exception))

    def test_port_conflict_detected(self) -> None:
        occupied_port = _free_port()
        keeper = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        keeper.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        keeper.bind(("127.0.0.1", occupied_port))
        keeper.listen(1)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                self.manager.start(port=occupied_port)
            self.assertIn("Port", str(ctx.exception))
            self.assertIn(str(occupied_port), str(ctx.exception))
        finally:
            keeper.close()


class StalePidFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.pid_path = Path(self.tmp) / "daemon.pid"
        self.manager = DaemonManager(self.pid_path)

    def tearDown(self) -> None:
        if self.pid_path.exists():
            self.pid_path.unlink()

    def test_stale_pid_detected_and_cleaned_up(self) -> None:
        self.pid_path.write_text("999999", encoding="utf-8")
        status = self.manager.get_status()
        self.assertEqual(status["status"], "stale")
        self.assertFalse(self.pid_path.exists())


class GracefulStopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.pid_path = Path(self.tmp) / "daemon.pid"
        self.manager = DaemonManager(self.pid_path)
        self._proc: subprocess.Popen | None = None

    def tearDown(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except OSError:
                pass
        if self.pid_path.exists():
            self.pid_path.unlink()

    def test_graceful_stop_removes_pid_file(self) -> None:
        self._proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.pid_path.write_text(str(self._proc.pid), encoding="utf-8")

        status = self.manager.get_status()
        self.assertEqual(status["status"], "running")
        self.assertEqual(status["pid"], self._proc.pid)

        stopped = self.manager.stop(timeout_sec=5.0)
        self.assertTrue(stopped)
        self.assertFalse(self.pid_path.exists())

    def test_stop_when_not_running_returns_false(self) -> None:
        self.assertFalse(self.manager.stop(timeout_sec=1.0))


if __name__ == "__main__":
    unittest.main()

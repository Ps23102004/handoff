"""Daemon lifecycle management for the handoff web server and worker."""
from __future__ import annotations

import os
import signal
import socket
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class DaemonManager:
    """Manages background daemon process state via PID files."""

    def __init__(self, pid_path: Path | str) -> None:
        self.pid_path = Path(pid_path)

    def _read_pid(self) -> Optional[int]:
        if not self.pid_path.exists():
            return None
        try:
            return int(self.pid_path.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            return None

    def _write_pid(self, pid: int) -> None:
        self.pid_path.parent.mkdir(parents=True, exist_ok=True)
        self.pid_path.write_text(str(pid), encoding="utf-8")

    def _remove_pid(self) -> None:
        if self.pid_path.exists():
            try:
                self.pid_path.unlink()
            except OSError:
                pass

    @staticmethod
    def _is_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    @staticmethod
    def _port_in_use(host: str, port: int) -> bool:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind((host, port))
            return False
        except OSError:
            return True
        finally:
            sock.close()

    def get_status(self, host: str = "127.0.0.1", port: int = 8765) -> Dict[str, Any]:
        pid = self._read_pid()
        if pid is None:
            return {"status": "stopped", "pid": None, "port": port, "host": host}

        if not self._is_alive(pid):
            self._remove_pid()
            return {"status": "stale", "pid": pid, "port": port, "host": host}

        return {
            "status": "running",
            "pid": pid,
            "port": port,
            "host": host,
        }

    def start(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        daemonize: bool = False,
        run_cmd: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        existing = self._read_pid()
        if existing is not None and self._is_alive(existing):
            raise RuntimeError("Already running")

        if existing is not None:
            self._remove_pid()

        if self._port_in_use(host, port):
            raise RuntimeError(f"Port {port} in use")

        if daemonize and run_cmd:
            pid = self._spawn_daemon(run_cmd)
        else:
            pid = os.getpid()

        self._write_pid(pid)
        return {
            "status": "running",
            "pid": pid,
            "port": port,
            "host": host,
        }

    def stop(self, timeout_sec: float = 5.0) -> bool:
        pid = self._read_pid()
        if pid is None:
            return False

        if not self._is_alive(pid):
            self._remove_pid()
            return False

        if pid == os.getpid():
            self._remove_pid()
            return True

        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            self._remove_pid()
            return False

        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if not self._is_alive(pid):
                self._remove_pid()
                return True
            time.sleep(0.05)

        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
        self._remove_pid()
        return True

    @staticmethod
    def _spawn_daemon(run_cmd: List[str]) -> int:
        pid = os.fork()
        if pid > 0:
            return pid

        os.setsid()
        devnull = os.open(os.devnull, os.O_RDWR)
        os.dup2(devnull, 0)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)

        cmd_list = list(run_cmd)
        os.execvp(cmd_list[0], cmd_list)
        os._exit(1)
